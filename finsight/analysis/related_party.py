"""Related-party transaction (RPT) disclosure checks (Phase 4 carry-over), from the annual reports of the 5 companies
with documents. Deterministic and cited; no LLM.

Per annual report:
  - AOC-2 (Companies Act s.188 form in the Board's report): each "not at arm's length basis" disclosure must be
    answered Nil / None / Not applicable. Anything else is a disclosed non-arm's-length RPT (a high red flag).
  - The declaration that all RPTs were at arm's length and in the ordinary course of business (quoted).
  - Pages that mention "material related party transactions" (SEBI LODR Reg. 23: above Rs 1,000 crore or 10% of
    consolidated turnover, which need shareholder approval). Listed for context; not a red flag by itself.
The size of transactions with the promoter group is read by finsight/analysis/promoter_rpt.py.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

from sqlalchemy import text
from sqlalchemy.engine import Connection

NOT_ARMS = re.compile(r"not at arm.s length basis", re.I)
NONE_ANSWER = re.compile(r"\b(nil|not applicable|none|no contracts|there were no|not entered into any|has not entered)\b",
                         re.I)
ANSWER_WINDOW = 250
ALL_ARMS = re.compile(r"[^.]{0,200}\b(transactions?|RPTs)\b[^.]{0,120}related part[^.]{0,200}arm.s length[^.]{0,120}"
                      r"|[^.]{0,60}\bRPTs\b[^.]{0,200}arm.s length[^.]{0,120}", re.I)
MATERIAL = re.compile(r"material related party transactions?", re.I)


@dataclass
class Quote:
    page: int
    text: str


@dataclass
class RPTCheck:
    symbol: str
    fiscal_year: int
    path: str
    known_at: date
    status: str                                      # clean | disclosed | not_found
    non_arms_length: list[Quote] = field(default_factory=list)    # AOC-2 answers that are not nil
    nil_declarations: list[Quote] = field(default_factory=list)   # AOC-2 answered nil / not applicable
    arms_length_statement: Quote | None = None
    material_rpt_pages: list[int] = field(default_factory=list)


def check_text(chunks: list[tuple[int, str]]) -> tuple[list[Quote], list[Quote], Quote | None, list[int]]:
    """(non-nil AOC-2 answers, nil AOC-2 answers, first all-at-arm's-length statement, pages naming material RPTs)."""
    bad, nil, stmt, material = [], [], None, set()
    for page, body in chunks:
        for m in NOT_ARMS.finditer(body):
            answer = body[m.end():m.end() + ANSWER_WINDOW]
            q = Quote(page, " ".join(body[max(0, m.start() - 80):m.end() + 160].split()))
            (nil if NONE_ANSWER.search(answer) else bad).append(q)
        if stmt is None and (m := ALL_ARMS.search(body)):
            stmt = Quote(page, " ".join(m.group(0).split()))
        if MATERIAL.search(body):
            material.add(page)
    return bad, nil, stmt, sorted(material)


def rpt_checks(conn: Connection, symbols: list[str] | None = None, as_of: date | None = None) -> list[RPTCheck]:
    docs = conn.execute(text("""
        SELECT DISTINCT path, symbol, fiscal_year, known_at FROM rag_chunks
        WHERE doc_type = 'annual_report' AND (CAST(:s AS text[]) IS NULL OR symbol = ANY(CAST(:s AS text[])))
          AND (CAST(:d AS date) IS NULL OR known_at <= CAST(:d AS date))
        ORDER BY symbol, fiscal_year"""), {"s": symbols, "d": as_of}).all()
    out = []
    for path, sym, fy, known in docs:
        chunks = [(p, t) for p, t in conn.execute(text(
            "SELECT page, text FROM rag_chunks WHERE path = :p AND chunk_type = 'text' ORDER BY ord"), {"p": path})]
        bad, nil, stmt, material = check_text(chunks)
        status = "disclosed" if bad else "clean" if (nil or stmt) else "not_found"
        out.append(RPTCheck(sym, fy, path, known, status, bad, nil, stmt, material))
    return out
