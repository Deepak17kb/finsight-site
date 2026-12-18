"""Size of related-party transactions with the promoter group, from the consolidated related-party note of each
annual report (Phase 4 carry-over). Deterministic, cited by page; no LLM.

How a note is read (config/promoter_rpt.yaml describes each company's layout):
  - The page is rebuilt as visual rows from PyMuPDF's word positions, because the stored table rows can split one
    printed table into two.
  - A row is a label followed by exactly as many numeric cells as the table has columns ('-' is zero). A line with
    no numbers that follows a row continues that row's label, e.g. "(including reimbursements)".
  - For TCS-style tables (one column per related-party group plus a Total), every row must satisfy
    sum(groups) == Total. Rows that fail are reported, never silently used.

Promoter status comes from the shareholding data (promoter_pct): a company with 0% promoter holding has no promoter
group. Companies whose promoters are individuals are reported as "not sized": their transactions sit in the KMP and
relatives tables, which this module does not read.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from functools import lru_cache

import yaml
from sqlalchemy import text
from sqlalchemy.engine import Connection

from finsight.config import ROOT
from finsight.rag.layout import clean, decode_calibri

CONFIG = ROOT / "config" / "promoter_rpt.yaml"
CRORE = Decimal(10) ** 7
NUM = re.compile(r"^\(?-?[\d,]+(\.\d+)?\)?$|^-$|^—$")
KEY_LINES = {                      # summary lines, matched on the row label
    "revenue": re.compile(r"^revenue from operations", re.I),
    "purchases": re.compile(r"^purchases? of goods and services", re.I),
    "brand_fees": re.compile(r"brand equity|brand (fee|royalty)", re.I),
    "dividends_paid": re.compile(r"dividend( paid)?$|^interim dividend", re.I),
}


@lru_cache(maxsize=1)
def load_config() -> dict:
    return yaml.safe_load(CONFIG.read_text(encoding="utf-8"))


def parse_number(tok: str) -> Decimal:
    if tok in ("-", "—"):
        return Decimal(0)
    neg = tok.startswith("(") and tok.endswith(")")
    v = Decimal(tok.strip("()").replace(",", ""))
    return -v if neg else v


@dataclass
class Row:
    label: str
    values: list[Decimal]


def page_lines(page) -> list[str]:
    """Visual lines of a PyMuPDF page: words grouped by vertical centre (3 pt bands), left to right."""
    bands: dict[int, list] = {}
    for w in page.get_text("words"):
        bands.setdefault(round((w[1] + w[3]) / 2 / 3), []).append(w)
    return [decode_calibri(clean(" ".join(w[4] for w in sorted(ws, key=lambda w: w[0]))))
            for _, ws in sorted(bands.items())]


def parse_rows(lines: list[str], ncols: int) -> list[Row]:
    """Rows of `ncols` trailing numbers; number-free lines directly after a row extend its label. The table ends at
    the first other line once rows have started (a new heading such as "Transactions with Key Managerial personnel"
    starts a different table with the same columns)."""
    rows: list[Row] = []
    attach = False
    for line in lines:
        if rows and not attach:
            break
        toks = line.split()
        nums: list[str] = []
        while toks and NUM.match(toks[-1]) and len(nums) < ncols:
            nums.insert(0, toks.pop())
        label = " ".join(toks)
        if len(nums) == ncols and label and not label[0].isdigit():
            rows.append(Row(label, [parse_number(t) for t in nums]))
            attach = True
        elif not nums and attach and label and (label[0] in "(" or label[0].islower()):
            rows[-1].label += " " + label
        else:
            attach = False
    return rows


def section_after(lines: list[str], pattern: str, squash: bool = False) -> list[str]:
    """Lines after the first one matching `pattern` (a regex, case-insensitive). With `squash`, spaces are removed
    from the line first (the pattern must have none): some PDFs split words ("Marc h 31, 2025")."""
    rx = re.compile(pattern, re.I)
    for i, line in enumerate(lines):
        if rx.search(line.replace(" ", "") if squash else " ".join(line.split())):
            return lines[i + 1:]
    return []


@dataclass
class PromoterRPT:
    symbol: str
    fiscal_year: int
    status: str                                  # sized | no_promoter | individuals | not_found | check_failed
    promoter_group: str
    path: str | None = None
    page: int | None = None
    known_at: date | None = None
    lines: dict[str, Decimal] = field(default_factory=dict)     # every row, promoter-group amount in rupees
    summary: dict[str, Decimal] = field(default_factory=dict)   # KEY_LINES that were found
    revenue_share: Decimal | None = None         # promoter-group revenue / consolidated revenue
    failed_rows: list[str] = field(default_factory=list)
    note: str = ""


def read_note(path: str, cfg: dict, fy: int) -> tuple[int | None, list[Row], list[str]]:
    """(page, promoter-group rows, rows failing the total check) for the current-year table, or (None, [], [])."""
    import pymupdf
    ncols = len(cfg["columns"])
    with pymupdf.open(ROOT / path) as doc:
        for i, page in enumerate(doc):
            lines = page_lines(page)
            body = section_after(lines, cfg["anchor"])
            if not body:
                continue
            if cfg["layout"] == "entity_columns":
                body = section_after(body, re.escape(cfg["period"].format(fy=fy).replace(" ", "")), squash=True)
            rows = parse_rows(body, ncols)
            if not rows:
                continue
            failed = []
            if cfg.get("total_column") is not None:
                t = cfg["total_column"]
                for r in rows:
                    if sum(v for j, v in enumerate(r.values) if j != t) != r.values[t]:
                        failed.append(r.label)
            if cfg["layout"] == "entity_columns":
                picked = [Row(r.label, [sum(r.values[j] for j in cfg["promoter_columns"])]) for r in rows]
            else:                                                         # year_columns: current year first
                picked = [Row(r.label, [r.values[0]]) for r in rows]
            return i + 1, picked, failed
    return None, [], []


def _revenue(conn: Connection, symbol: str, fy: int, d: date | None) -> Decimal | None:
    v = conn.execute(text("""
        SELECT value FROM headline_facts(COALESCE(CAST(:d AS date), current_date), 'headline',
                                         ARRAY[CAST(:s AS text)], ARRAY['revenue'])
        WHERE period_type = 'annual' AND fiscal_year = :fy"""), {"d": d, "s": symbol, "fy": fy}).scalar()
    return Decimal(v) if v is not None else None


def _promoter_pct(conn: Connection, symbol: str, fy_end: date, d: date | None) -> Decimal | None:
    """Promoter holding at the fiscal year's end (the last pattern on or before it)."""
    v = conn.execute(text("""
        SELECT promoter_pct FROM shareholding WHERE symbol = :s AND period_end <= :fy_end
          AND (CAST(:d AS date) IS NULL OR known_at <= :d)
        ORDER BY period_end DESC, known_at DESC LIMIT 1"""), {"s": symbol, "fy_end": fy_end, "d": d}).scalar()
    return Decimal(v) if v is not None else None


def promoter_rpts(conn: Connection, symbols: list[str] | None = None, as_of: date | None = None) -> list[PromoterRPT]:
    """One result per annual report of the companies with documents, as known on `as_of`."""
    cfgs = load_config()
    docs = conn.execute(text("""
        SELECT DISTINCT path, symbol, fiscal_year, known_at FROM rag_chunks
        WHERE doc_type = 'annual_report' AND (CAST(:s AS text[]) IS NULL OR symbol = ANY(CAST(:s AS text[])))
          AND (CAST(:d AS date) IS NULL OR known_at <= CAST(:d AS date))
        ORDER BY symbol, fiscal_year"""), {"s": symbols, "d": as_of}).all()
    out = []
    for path, sym, fy, known in docs:
        cfg = cfgs.get(sym)
        if cfg is None:
            continue
        group = " ".join(str(cfg.get("promoter_group", "")).split())
        pct = _promoter_pct(conn, sym, date(fy, 3, 31), as_of)
        if pct is not None and pct == 0:
            out.append(PromoterRPT(sym, fy, "no_promoter", "none", path, None, known,
                                   note="The shareholding pattern shows 0% promoter holding, so there is no "
                                        "promoter group."))
            continue
        if cfg["layout"] == "individuals":
            out.append(PromoterRPT(sym, fy, "individuals", group, path, None, known,
                                   note="The promoters are individuals; their transactions are in the key "
                                        "management personnel and relatives tables, which are not sized here."))
            continue
        page, rows, failed = read_note(path, cfg, fy)
        if page is None:
            out.append(PromoterRPT(sym, fy, "not_found", group, path, None, known,
                                   note="The related-party note was not found with this company's layout."))
            continue
        scale = CRORE if cfg.get("unit") == "crore" else Decimal(1)
        lines = {r.label: r.values[0] * scale for r in rows}
        summary = {}
        for key, rx in KEY_LINES.items():
            hit = next((v for k, v in lines.items() if rx.search(k)), None)
            if hit is not None:
                summary[key] = hit
        rev = _revenue(conn, sym, fy, as_of)
        share = (summary["revenue"] / rev) if rev and "revenue" in summary else None
        out.append(PromoterRPT(sym, fy, "check_failed" if failed else "sized", group, path, page, known, lines,
                               summary, share, failed))
    return out


def fmt_crore(v: Decimal) -> str:
    """Rupees -> 'Rs 1,23,456 crore' style with Indian grouping, as printed in the reports."""
    n = int((v / CRORE).to_integral_value())
    s = str(abs(n))
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        head = ",".join(re.findall(r"\d{1,2}(?=(?:\d{2})*$)", head))
        s = f"{head},{tail}"
    return ("-" if n < 0 else "") + s


SUMMARY_NAMES = {"revenue": "revenue from the promoter group", "purchases": "purchases of goods and services",
                 "brand_fees": "brand equity contribution", "dividends_paid": "dividends paid to the promoter group"}


def latest(conn: Connection, symbol: str, as_of: date | None = None) -> PromoterRPT | None:
    """The newest annual report's result for one company, as known on `as_of`."""
    res = promoter_rpts(conn, [symbol], as_of)
    return max(res, key=lambda r: r.fiscal_year) if res else None


def citation(r: PromoterRPT) -> str:
    """`path#page=N`, the agents' citation form for a document page (schemas.Evidence.citation)."""
    return f"{r.path}#page={r.page}" if r.page else (r.path or "")


def describe(r: PromoterRPT) -> str:
    """One cited sentence for the Writer and the dashboard. Every figure is as printed in the note (Rs crore)."""
    if r.status in ("no_promoter", "individuals", "not_found"):
        return f"{r.symbol} FY{r.fiscal_year} annual report: {r.note}"
    parts = [f"{SUMMARY_NAMES[k]} ₹{fmt_crore(v)} crore" for k, v in r.summary.items()]
    share = (f"; promoter-group revenue is {float(r.revenue_share) * 100:.2f}% of consolidated revenue"
             if r.revenue_share is not None else "")
    check = (" The note's columns did not add up to its Total on: " + "; ".join(r.failed_rows) + "."
             if r.failed_rows else "")
    return (f"{r.symbol} FY{r.fiscal_year} consolidated related-party note (page {r.page}), transactions with the "
            f"promoter group ({r.promoter_group}): " + ", ".join(parts) + share + "." + check)
