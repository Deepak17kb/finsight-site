"""Company dashboard data for the API (Phase 6), as JSON-ready dicts, point in time.

Every section comes from the same code the research note and the Model Agent use: the ratio engine over the checked
XBRL facts, prices_clean against NIFTY IT, the results event study, the governance red-flag rules, the guidance
track record, the earnings-call diff and the annual-report change detector. Nothing here calls an LLM. Sections that
need documents are given only for companies with ``doc_coverage`` (CLAUDE.md §4); for the others they say why not.
"""

from __future__ import annotations

import json
import math
from datetime import date, timedelta
from typing import Any

import pandas as pd
from sqlalchemy import Connection, text

from finsight.config import DEMO

CRORE = 1e7
NO_DOCS = ("FinSight has financial and governance data for {name} but no annual reports or call transcripts, so it "
           "cannot report management commentary.")
if DEMO:
    NO_DOCS = ("This hosted demo has financial and governance data for {name} but no annual reports or call "
               "transcripts, so it cannot report management commentary.")


def jsonable(obj: Any) -> Any:
    """numpy scalars, dates, NaN and Decimals made JSON-safe (NaN becomes null)."""
    def default(o):
        if hasattr(o, "item"):
            return o.item()
        if hasattr(o, "isoformat"):
            return o.isoformat()
        return str(o)

    def clean(o):
        if isinstance(o, float) and (math.isnan(o) or math.isinf(o)):
            return None
        if isinstance(o, dict):
            return {str(k): clean(v) for k, v in o.items()}
        if isinstance(o, list):
            return [clean(v) for v in o]
        return o
    return clean(json.loads(json.dumps(obj, default=default)))


def _num(v, scale: float = 1.0, nd: int = 2) -> float | None:
    if v is None or (isinstance(v, float) and math.isnan(v)) or pd.isna(v):
        return None
    return round(float(v) / scale, nd)


def companies(conn: Connection) -> list[dict]:
    rows = conn.execute(text("SELECT symbol, name, segment, doc_coverage FROM public.companies ORDER BY segment, symbol"))
    return [dict(r._mapping) for r in rows]


def company_row(conn: Connection, symbol: str) -> dict | None:
    r = conn.execute(text("SELECT symbol, name, segment, doc_coverage FROM public.companies WHERE symbol = :s"),
                     {"s": symbol}).first()
    return dict(r._mapping) if r else None


# Bump when the dashboard's shape or contents change, so cached dashboards built by older code are not served.
# 2: governance gains `promoter_rpt` (2026-12-13).
DASHBOARD_VERSION = 2


def data_stamp(conn: Connection) -> str:
    """Changes whenever a loader finishes, so cached dashboards never outlive the data they were built from."""
    return str(conn.execute(text("SELECT max(finished_at) FROM ingest_runs")).scalar())


def financials(conn: Connection, symbol: str, d: date, years: int = 6, quarters: int = 8) -> dict:
    from finsight.analysis.ratios import compute_ratios
    from finsight.facts import facts_frame

    df = compute_ratios(facts_frame(conn, d, [symbol], None, consolidated=None))
    if df.empty:
        return {"annual": [], "quarterly": []}

    def rows(f: pd.DataFrame, label) -> list[dict]:
        out = []
        for r in f.itertuples():
            g = lambda c: getattr(r, c, None)                                                       # noqa: E731
            out.append({"period": label(r), "fiscal_year": int(r.fiscal_year),
                        "fiscal_quarter": None if pd.isna(r.fiscal_quarter) else int(r.fiscal_quarter),
                        "revenue_cr": _num(g("revenue"), CRORE, 0), "net_profit_cr": _num(g("net_profit"), CRORE, 0),
                        "operating_margin": _num(g("operating_margin"), 0.01), "net_margin": _num(g("net_margin"), 0.01),
                        "revenue_yoy": _num(g("revenue_yoy"), 0.01), "net_profit_yoy": _num(g("net_profit_yoy"), 0.01),
                        "roe": _num(g("roe"), 0.01), "debt_to_equity": _num(g("debt_to_equity"))})
        return out
    ann = df[df.period_type == "annual"].sort_values("fiscal_year").tail(years)
    qtr = df[df.period_type == "quarter"].sort_values(["fiscal_year", "fiscal_quarter"]).tail(quarters)
    return {"annual": rows(ann, lambda r: f"FY{r.fiscal_year}"),
            "quarterly": rows(qtr, lambda r: f"Q{int(r.fiscal_quarter)} FY{r.fiscal_year}"),
            "note": "Ratio engine over exchange XBRL figures cross-checked against the annual reports. Margins, growth "
                    "and ROE in %; money in INR crore. Operating margin uses EBIT = PBT + finance cost - other income "
                    "- exceptional items."}


def prices(conn: Connection, symbol: str, d: date, years: int = 3) -> dict:
    """Weekly closes of the company and NIFTY IT, both rebased to 100 on the first common week."""
    df = pd.read_sql(text("""SELECT symbol, date, adj_close FROM prices_clean
                             WHERE symbol IN (:s, 'NIFTY_IT') AND date > :a AND date <= :d ORDER BY date"""),
                     conn, params={"s": symbol, "a": d - timedelta(days=365 * years), "d": d})
    if df.empty or symbol not in set(df.symbol):
        return {"series": [], "note": "No price history."}
    w = (df.pivot(index="date", columns="symbol", values="adj_close").astype(float)
         .pipe(lambda x: x.set_index(pd.to_datetime(x.index))).resample("W-FRI").last().dropna())
    if w.empty:
        return {"series": [], "note": "No overlapping price history with NIFTY IT."}
    w = w / w.iloc[0] * 100
    series = [{"date": i.date().isoformat(), "company": round(r[symbol], 2),
               "nifty_it": round(r["NIFTY_IT"], 2) if "NIFTY_IT" in w else None} for i, r in w.iterrows()]
    last = df[df.symbol == symbol].iloc[-1]
    return {"series": series, "last_date": last.date.isoformat() if hasattr(last.date, "isoformat") else str(last.date),
            "note": "Total-return index (adjusted closes), weekly, rebased to 100."}


def results_reactions(conn: Connection, symbol: str, d: date, n: int = 8) -> list[dict]:
    from finsight.agents.model import reactions

    df = reactions(conn, [symbol])
    if df.empty:
        return []
    df = df[pd.to_datetime(df.event_date).dt.date <= d].sort_values("event_date").tail(n)
    return [{"results": f"Q{int(r.fiscal_quarter)} FY{int(r.fiscal_year)}", "published": str(r.event_date),
             "car_m1_p1": _num(r.car_m1_p1, 0.01), "t": _num(r.t_car_m1_p1), "car_p2_p10": _num(r.car_p2_p10, 0.01)}
            for r in df.itertuples()]


def governance(conn: Connection, symbol: str, d: date) -> dict:
    from finsight.analysis.governance_flags import RULES, red_flags

    from finsight.analysis import promoter_rpt as pr

    flags = red_flags(conn, symbol, d)
    rpt = pr.latest(conn, symbol, d)
    return {"rules": len(RULES),
            "promoter_rpt": None if rpt is None else {
                "fiscal_year": rpt.fiscal_year, "status": rpt.status, "text": pr.describe(rpt),
                "path": rpt.path, "page": rpt.page,
                "lines_crore": {k: float(v / pr.CRORE) for k, v in rpt.lines.items()}},
            "flags": [{"rule": f.rule, "severity": f.severity, "title": f.title,
                       "evidence": [{"date": e.date, "source": e.source, "ref": e.ref, "detail": e.detail}
                                    for e in f.evidence]} for f in flags]}


def credibility(conn: Connection, symbol: str, d: date) -> dict:
    from finsight.analysis.credibility import load_items, score, summarise

    s = score(load_items(conn, d))
    s = s[s["symbol"] == symbol] if not s.empty else s
    sm = summarise(s)
    keep = ["metric", "basis", "target_fy", "given_in", "low", "high", "actual", "status", "page", "path", "quote",
            "actual_page", "actual_path"]
    return {"summary": sm.iloc[0].to_dict() if not sm.empty else None,
            "statements": [] if s.empty else s[keep].sort_values(["target_fy", "metric"]).to_dict("records")}


def latest_call(conn: Connection, symbol: str, d: date) -> dict | None:
    from finsight.analysis.call_diff import compare_calls

    return compare_calls(conn, symbol, as_of=d)


def report_change(conn: Connection, symbol: str, d: date) -> dict | None:
    from finsight.analysis.report_diff import compare

    years = [y for (y,) in conn.execute(text(
        """SELECT DISTINCT fiscal_year FROM documents WHERE symbol = :s AND doc_type = 'annual_report' AND is_current
           AND known_at <= :d ORDER BY 1"""), {"s": symbol, "d": d})]
    if len(years) < 2:
        return None
    return compare(conn, symbol, years[-2], years[-1])


def dashboard(conn: Connection, symbol: str, d: date) -> dict | None:
    c = company_row(conn, symbol)
    if c is None:
        return None
    out: dict[str, Any] = {"company": c, "as_of": d.isoformat(), "financials": financials(conn, symbol, d),
                           "prices": prices(conn, symbol, d), "results_reactions": results_reactions(conn, symbol, d),
                           "governance": governance(conn, symbol, d)}
    if c["doc_coverage"]:
        out |= {"credibility": credibility(conn, symbol, d), "latest_call": latest_call(conn, symbol, d),
                "report_change": report_change(conn, symbol, d), "documents_note": None}
    else:
        out |= {"credibility": None, "latest_call": None, "report_change": None,
                "documents_note": NO_DOCS.format(name=c["name"])}
    return jsonable(out)
