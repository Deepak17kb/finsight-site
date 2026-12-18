"""Load PDF-extracted figures into financial_facts (source='pdf') with page-level refs."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

from sqlalchemy import Connection

from finsight.config import ROOT
from finsight.facts import Fact, UpsertResult, upsert_fact
from finsight.ingest.pdf_financials import UNITS, ReportFacts, ResultsFacts
from finsight.ingest.runs import last_ok_sha, record_run

PARSER_VERSION = "2"   # 2: damaged figures re-read from the PDF's own spaces (TCS FY2026)
LOADER_AR = "pdf_annual_report"
LOADER_RES = "pdf_results"


def _scale(metric: str, v: Decimal, unit: str) -> Decimal:
    return v if metric.startswith("eps") else v * UNITS[unit]


def _rel(p: Path) -> str:
    try:
        return p.resolve().relative_to(ROOT).as_posix()
    except ValueError:
        return p.as_posix()


def _upsert_all(conn: Connection, facts: list[Fact], unit: str) -> dict[str, int]:
    """Rounding of the presentation unit is not a restatement: a figure printed as
    Rs 6,900.4 cr (from Rs million) and later as Rs 6,900 cr is the same figure."""
    counts: dict[str, int] = {}
    money_tol = UNITS["crore"] / 2   # coarsest presentation unit used by these reports
    for f in facts:
        tol = Decimal("0.005") if f.metric.startswith("eps") else money_tol
        res = upsert_fact(conn, f, tolerance=tol)
        counts[res.value] = counts.get(res.value, 0) + 1
    return counts


def _written(counts: dict[str, int]) -> int:
    return sum(counts.get(k.value, 0) for k in (UpsertResult.INSERTED, UpsertResult.RESTATED, UpsertResult.BACKDATED))


def load_annual_report(conn: Connection, rf: ReportFacts) -> dict[str, int]:
    target = _rel(rf.path)
    sha = f"{rf.sha256}|parser={PARSER_VERSION}"
    if last_ok_sha(conn, LOADER_AR, target) == sha:
        record_run(conn, LOADER_AR, target, "skipped_unchanged", sha)
        return {"skipped": 1}
    ex = rf.extracted
    if ex is None:
        record_run(conn, LOADER_AR, target, "error", sha, details={"reason": "consolidated P&L page not found"})
        return {"no_page": 1}
    ref = f"{target}#page={ex.page}&sha256={rf.sha256[:16]}&known_at={rf.known_at_basis}"
    facts = []
    for year, values in ((rf.fiscal_year, ex.current), (rf.fiscal_year - 1, ex.previous)):
        for metric, v in values.items():
            facts.append(Fact(symbol=rf.symbol, metric=metric, period_type="annual", fiscal_year=year,
                              consolidated=True, value=_scale(metric, v, ex.unit), known_at=rf.known_at,
                              source="pdf", source_ref=ref))
    counts = _upsert_all(conn, facts, ex.unit)
    record_run(conn, LOADER_AR, target, "ok", sha, _written(counts),
               {"symbol": rf.symbol, "page": ex.page, "unit": ex.unit, "corrupt": sorted(ex.corrupt), **counts})
    return counts


def load_results(conn: Connection, rs: ResultsFacts) -> dict[str, int]:
    target = _rel(rs.path)
    sha = f"{rs.sha256}|parser={PARSER_VERSION}"
    if last_ok_sha(conn, LOADER_RES, target) == sha:
        record_run(conn, LOADER_RES, target, "skipped_unchanged", sha)
        return {"skipped": 1}
    if rs.page is None:
        record_run(conn, LOADER_RES, target, "error", sha, details={"reason": "consolidated results table not found"})
        return {"no_page": 1}
    ref = f"{target}#page={rs.page}&sha256={rs.sha256[:16]}&known_at={rs.known_at_basis}"
    if rs.unit_inferred:
        ref += "&unit=inferred"   # the cross-check never auto-prefers such values
    facts = []
    for (ptype, fy, fq), values in rs.periods.items():
        for metric, v in values.items():
            facts.append(Fact(symbol=rs.symbol, metric=metric, period_type=ptype, fiscal_year=fy, fiscal_quarter=fq,
                              consolidated=True, value=_scale(metric, v, rs.unit), known_at=rs.known_at,
                              source="pdf", source_ref=ref))
    counts = _upsert_all(conn, facts, rs.unit)
    record_run(conn, LOADER_RES, target, "ok", sha, _written(counts), {"symbol": rs.symbol, "page": rs.page, **counts})
    return counts
