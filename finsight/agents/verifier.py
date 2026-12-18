"""Verifier Agent: code, not an LLM, decides whether a draft may be shown (CLAUDE.md rule 2 and section 4).

Checks, per sentence:
- every evidence id cited exists;
- a sentence that states a figure cites evidence, and each of its figures occurs in the evidence that sentence
  cites (or in the question, or is the result of a calculation that code did on figures from cited evidence);
- a sentence about what management said, guided or expects cites a document page or a document-based engine;
- no such sentence is about a company without documents (``companies.doc_coverage``), whatever it cites.
- v2 (finsight/agents/claim_checks.py): the words around a figure must not contradict the evidence: direction
  words against "from A to B" and against computed changes, the metric a figure is given as against the line it
  sits on in the evidence, and percentage against amount.
The answer as a whole must cite something. Any failure sends the draft back to the Writer with the problems named.

Known limit (README): a figure taken from the wrong line whose label is copied correctly still passes, and periods
are not checked. ``FINSIGHT_VERIFIER=v1`` switches the v2 checks off (for A/B runs).
"""

from __future__ import annotations

import os
import re

from finsight.agents.claim_checks import direction_problems, label_and_unit_problems
from finsight.agents.planner import detect_companies
from finsight.agents.schemas import Draft, Evidence, Verdict
from finsight.rag.answer import compute
from finsight.rag.figures import figure_set, figures, found

V2 = os.getenv("FINSIGHT_VERIFIER", "v2").lower() != "v1"
VERIFIER_VERSION = "verifier-v2" if V2 else "verifier-v1"
CITE = re.compile(r"\[((?:[QRM]\d+)(?:\s*[,;]\s*[QRM]\d+)*)\]")
CALC = re.compile(r"\{(\w+)\}")
COMMENTARY = re.compile(
    r"\b(said|says|stated|states|mentioned|mentions|commented|comments|remarked|told|noted|highlighted|explained|"
    r"management|guidance|guided|guides|expects?|expected|expecting|outlook|believes?|according to|strategy|"
    r"aspiration|aims? to|plans? to|intends? to|attributed)\b", re.I)
INABILITY = re.compile(r"\b(no (annual reports?|documents?|transcripts?|call transcripts)|cannot|can't|could not|"
                       r"not (available|covered)|does not (hold|have)|no data)\b", re.I)


def sentences(text: str) -> list[str]:
    """Split after . ! ? (not a decimal point), keeping citation brackets that follow with their sentence."""
    out, start = [], 0
    for m in re.finditer(r"[.!?](?!\d)((?:\s*\[[^\]]*\])*)(?=\s+[A-Z(\"'“‘₹\d]|\s*$)", text):
        out.append(text[start:m.end()].strip())
        start = m.end()
    rest = text[start:].strip()
    if rest:
        out.append(rest)
    return [s for s in out if s]


def cited_ids(text: str) -> list[str]:
    return list(dict.fromkeys(i for g in CITE.findall(text) for i in re.split(r"\s*[,;]\s*", g)))


def verify(draft: Draft, evidence: list[Evidence], *, question: str, no_docs: set[str]) -> Verdict:  # noqa: C901
    """``no_docs``: every company without documents (not only those named in the question)."""
    problems: list[str] = []
    by_id = {e.id: e for e in evidence}
    sets = {e.id: figure_set(e.text) for e in evidence}
    q_set = figure_set(question)
    cited = cited_ids(draft.answer)
    unknown = [i for i in cited if i not in by_id]
    if unknown:
        problems.append(f"cites evidence that does not exist: {unknown}")
    if not [i for i in cited if i in by_id]:
        problems.append("no evidence is cited")

    values: dict[str, str] = {}
    pool = [sets[i] for i in cited if i in sets]
    for c in draft.calculations:
        for side in (c.a, c.b):
            f = figures(side, keep_years=True)
            if not f or not found(f[0], pool, strict=False):
                problems.append(f"calculation {c.name} uses {side!r}, which is not in the evidence the answer cites")
        r = compute(c)
        if r is None:
            problems.append(f"calculation {c.name} cannot be computed from {c.a!r} and {c.b!r}")
        else:
            values[c.name.strip("{} ")] = r
    for name in CALC.findall(draft.answer):
        if name not in values:
            problems.append(f"{{{name}}} has no matching calculation")
    # Only a percent change's sign is checked against the verb before it. A difference with a and b swapped keeps its
    # size, and "a decline of {c2}" with a positive {c2} reads correctly (set 3, H004 and H006, rejected by the first
    # v2 run); a swapped percent change has the wrong base, so its number itself is wrong.
    pct_changes = {k: v for k, v in values.items()
                   if any(c.name.strip("{} ") == k and c.op == "percent_change" for c in draft.calculations)}

    for n, s in enumerate(sentences(draft.answer), 1):
        ids = [i for i in cited_ids(s) if i in by_id]
        plain = CALC.sub(" ", CITE.sub(" ", s))
        figs = figures(plain)
        if figs and not ids:
            problems.append(f"sentence {n} states figures but cites no evidence: {s[:80]!r}")
        elif figs:
            here = [sets[i] for i in ids] + [q_set]
            for f in figs:
                if not found(f, here, strict=False):
                    problems.append(f"figure {f.value} in sentence {n} is not in the evidence it cites ({', '.join(ids)})")
            if V2:
                problems += label_and_unit_problems(plain, n, [by_id[i] for i in ids], question)
        if V2:
            problems += direction_problems(CITE.sub(" ", s), n, pct_changes)
        if COMMENTARY.search(plain) and not INABILITY.search(plain):
            named = set(detect_companies(plain))
            bad = sorted(named & no_docs)
            if bad:
                problems.append(f"sentence {n} reports commentary about {', '.join(bad)}, which FinSight has no documents "
                                "for; give only its figures")
            elif not any(by_id[i].kind != "numbers" for i in ids):
                problems.append(f"sentence {n} reports what management said or expects but cites no document page "
                                "or analysis engine")

    text = draft.answer
    for name, v in values.items():
        text = text.replace(f"{{{name}}}", v)
    return Verdict(ok=not problems, text=re.sub(r"%\s*%", "%", text), cited=[i for i in cited if i in by_id],
                   problems=list(dict.fromkeys(problems)))


def unsupported_figures(text: str, evidence: list[Evidence], question: str) -> bool:
    """For refusal texts: does the text state a figure found in no evidence and not in the question?"""
    sets = [figure_set(e.text) for e in evidence] + [figure_set(question)]
    return any(not found(f, sets, strict=False) for f in figures(CITE.sub(" ", text)))
