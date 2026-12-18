"""Query rewriting with the local LLM: one question -> a few search queries.

The LLM only rephrases. Two guards keep it from adding facts:
- a rewrite containing a figure that is not in the question is dropped;
- a rewrite that names a company or a fiscal period the question did not is dropped
  (search is already restricted to the right companies).
"""

from __future__ import annotations

import re

from pydantic import BaseModel, Field
from sqlalchemy import Connection, text

from finsight.llm import LLMError, complete

MAX_QUERIES = 3
PROMPT_VERSION = "1"

_SYSTEM = """You turn a question about an Indian listed company into search queries for its annual reports and \
earnings-call transcripts. You never answer the question and never add facts, figures, companies or dates.
Write 3 short queries (4 to 14 words each) that could match the wording of the document that holds the answer:
1. the question as a plain statement of what to find;
2. the wording a formal financial statement or table would use for it;
3. the wording management would use when speaking about it.
Keep any fiscal period exactly as the question writes it."""

_RETRY = """You help when a first search of a company's annual reports and earnings-call transcripts found nothing \
relevant. Write 3 different search queries (4 to 14 words each) for the same question, using other words a document \
might use: synonyms, the broader topic, or the name of the report section or note where it would appear. \
You never answer the question and never add facts, figures, companies or dates."""


class Queries(BaseModel):
    queries: list[str] = Field(description="search queries")


def _allowed(q: str, question: str, names: set[str]) -> bool:
    if not 2 <= len(q.split()) <= 30:
        return False
    known = set(re.findall(r"\d+(?:[.,]\d+)*", question))
    if any(n not in known for n in re.findall(r"\d+(?:[.,]\d+)*", q)):
        return False
    low, ql = q.lower(), question.lower()
    return not any(n in low and n not in ql for n in names)


def company_names(conn: Connection) -> set[str]:
    out: set[str] = set()
    for sym, name in conn.execute(text("SELECT symbol, name FROM companies")):
        out |= {sym.lower(), name.lower(), name.lower().split()[0]}
    return {n for n in out if len(n) > 2}


def rewrite(question: str, names: set[str], *, retry: bool = False, model: str | None = None) -> list[str]:
    """Search queries for the question, without the question itself. Empty if the LLM is unavailable
    or nothing passed the guards: retrieval then simply uses the question."""
    try:
        out, _ = complete(Queries, _RETRY if retry else _SYSTEM, f"Question: {question}", provider="ollama", model=model,
                          max_tokens=700)
    except (LLMError, OSError):
        return []
    seen, keep = {question.lower().strip(" ?.")}, []
    for q in out.queries:
        q = re.sub(r"\s+", " ", q).strip(" \"'")
        if _allowed(q, question, names) and q.lower().strip(" ?.") not in seen:
            seen.add(q.lower().strip(" ?."))
            keep.append(q)
    return keep[:MAX_QUERIES]
