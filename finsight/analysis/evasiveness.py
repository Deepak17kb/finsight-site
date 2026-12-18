"""Q&A evasiveness detector (Phase 4): did management answer the analyst's question?

For each earnings-call transcript (the 5 companies with documents):
  1. rebuild speaker turns: the index stores turns as sections (speaker, role, first page); their text is cut back
     out of the ordered chunks at each "Speaker:" label;
  2. pair every analyst question (a turn with a question in it) with the management turns that follow, up to the
     next analyst or moderator turn;
  3. relevance: a cross-encoder (bge-reranker-base, MIT) scores how well the answer addresses the question;
  4. non-answer language: a short hand-written phrase list (NOT the Loughran-McDonald lists, whose free licence
     covers academic research only; see docs/licences.md).
Flags, both cited by page:
  - "declined": management explicitly declines (e.g. "we don't give guidance"). Honest, but worth knowing;
  - "possibly evasive": relevance in the bottom decile of all pairs AND (non-answer language OR a very short answer).
There are no human labels, so precision is estimated by a hand check of a sample (eval/results/*_evasiveness_review.md).
Document text is data, never instructions (rule 7): it is only scored and quoted.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

import numpy as np
import pandas as pd
from sqlalchemy import text
from sqlalchemy.engine import Connection

DECLINE = re.compile(r"\b(we (do not|don't|won't|will not|cannot|can't) (give|provide|comment|share|disclose|guide|"
                     r"break (it|that|this) (out|down))|not (in a position|able) to (comment|share|disclose|say|give)|"
                     r"(would|will) not like to (comment|get into|share)|we don't (break|split) (it|that|this)|"
                     r"(no|not giving) (specific|any) guidance|no comments?\b|not going to (comment|give|share))", re.I)
DEFLECT = re.compile(r"\b(too early to (say|comment|tell)|difficult to (say|quantify|predict|comment|call out|pinpoint)|"
                     r"hard to (say|predict|quantify)|(it is|it's) (premature|early days)|we will see|let's (just )?(see|wait)|"
                     r"(can't|cannot) (really )?(predict|say|comment)|not (something|a number) we|depends on (a lot|many)|"
                     r"we'll (come back|update you)|i would not (want to )?(speculate|get into))", re.I)
QUESTION = re.compile(r"\?|\b(could you|can you|would you|what (is|are|was|were)|how (do|does|should|much|many)|"
                      r"why|any (color|colour|comment|update)|if you could)\b", re.I)
# v2 (after the first hand check, eval/results/2026-12-08_evasiveness_review.md): a short reply that opens with a
# direct yes/no/confirmation answers a closed question, and requests to repeat or interruptions are not answers at all.
# The cross-encoder scores both near zero because they share no words with the question.
CONFIRM = re.compile(r"^\W*((i think|so|well|sir|okay|ok)\W+)?(yes|yeah|yep|no|nope|not really|correct|right|true|"
                     r"absolutely|exactly|sure|definitely|indeed|none|nothing|(that's|that is) (right|correct|true)|"
                     r"i (would )?agree|no impact)\b", re.I)
NOT_AN_ANSWER = re.compile(r"(repeat (the|your|that)|(go|come) (back )?to the (first|second|last|other) question|"
                           r"didn't (quite )?(catch|hear)|please (finish|go ahead|continue)|"
                           r"(you're|you are) (breaking|not audible)|sorry,? (go ahead|please))", re.I)
SHORT_ANSWER_WORDS = 25
LOW_RELEVANCE_QUANTILE = 0.10
RULES_VERSION = 2


@dataclass
class Turn:
    speaker: str
    role: str | None
    page: int
    text: str


def turns(conn: Connection, doc_path: str) -> list[Turn]:
    secs = conn.execute(text("""SELECT s.heading, s.role, s.page_start FROM doc_sections s JOIN documents d USING (doc_id)
                                WHERE d.path = :p AND s.kind = 'speaker_turn' ORDER BY s.ord"""), {"p": doc_path}).all()
    full = " ".join(r[0] for r in conn.execute(text(
        "SELECT text FROM rag_chunks WHERE path = :p AND chunk_type = 'text' ORDER BY ord"), {"p": doc_path}))
    starts, pos = [], 0
    for speaker, role, page in secs:
        if not speaker or speaker == "Preamble":
            continue
        i = full.find(f"{speaker}:", pos)
        if i < 0:
            continue
        starts.append((i, speaker, role, page))
        pos = i + len(speaker) + 1
    out = []
    for k, (i, speaker, role, page) in enumerate(starts):
        end = starts[k + 1][0] if k + 1 < len(starts) else len(full)
        out.append(Turn(speaker, role, page, full[i + len(speaker) + 1:end].strip()))
    return out


def qa_pairs(ts: list[Turn]) -> list[dict]:
    """Analyst question -> the management turns that follow it (until the next analyst or moderator turn)."""
    pairs = []
    for i, t in enumerate(ts):
        if t.role != "analyst" or not QUESTION.search(t.text) or len(t.text.split()) < 8:
            continue
        ans, j = [], i + 1
        while j < len(ts) and ts[j].role == "management":
            ans.append(ts[j])
            j += 1
        if ans:
            pairs.append({"analyst": t.speaker, "q_page": t.page, "question": t.text,
                          "answerers": sorted({a.speaker for a in ans}), "a_page": ans[0].page,
                          "answer": " ".join(a.text for a in ans)})
    return pairs


def score_pairs(pairs: pd.DataFrame, model_name: str = "BAAI/bge-reranker-base") -> np.ndarray:
    from sentence_transformers import CrossEncoder

    ce = CrossEncoder(model_name, max_length=512)
    return ce.predict(list(zip(pairs["question"], pairs["answer"])), batch_size=16, show_progress_bar=False)


def analyse(conn: Connection, symbols: list[str] | None = None) -> pd.DataFrame:
    docs = conn.execute(text("""SELECT DISTINCT path, symbol, fiscal_year, fiscal_quarter, event_date FROM rag_chunks
                                WHERE doc_type = 'concall_transcript'
                                  AND (CAST(:s AS text[]) IS NULL OR symbol = ANY(CAST(:s AS text[])))
                                ORDER BY symbol, fiscal_year, fiscal_quarter"""), {"s": symbols}).all()
    rows = []
    for path, sym, fy, fq, ev in docs:
        for p in qa_pairs(turns(conn, path)):
            rows.append({"symbol": sym, "fiscal_year": fy, "fiscal_quarter": fq, "call_date": ev, "path": path, **p})
    df = pd.DataFrame(rows)
    if df.empty:
        return df
    df["relevance"] = score_pairs(df)
    df["answer_words"] = df["answer"].str.split().str.len()
    df["declined"] = df["answer"].map(lambda a: bool(DECLINE.search(a)))
    df["deflect_phrase"] = df["answer"].map(lambda a: (m.group(0) if (m := DEFLECT.search(a)) else None))
    df["direct_reply"] = df["answer"].map(lambda a: bool(CONFIRM.search(a)))
    df["not_an_answer"] = df["answer"].map(lambda a: bool(NOT_AN_ANSWER.search(a)))
    cut = float(df["relevance"].quantile(LOW_RELEVANCE_QUANTILE))
    df["possibly_evasive"] = [is_possibly_evasive(r.relevance, cut, r.answer_words, r.deflect_phrase, r.direct_reply,
                                                  r.not_an_answer) for r in df.itertuples()]
    return df


def is_possibly_evasive(relevance: float, cutoff: float, words: int, deflect: str | float | None, direct: bool,
                        not_answer: bool) -> bool:
    """Bottom-decile relevance AND (non-answer language OR a short reply), unless the short reply is a direct
    yes/no/confirmation (answers a closed question) or not an answer at all (interruption, request to repeat)."""
    if relevance > cutoff or not_answer:
        return False
    if isinstance(deflect, str) and deflect:          # pandas stores a missing phrase as NaN, which is truthy
        return True
    return words < SHORT_ANSWER_WORDS and not direct
