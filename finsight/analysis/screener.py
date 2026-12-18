"""Peer screener: rank all 26 companies on one ratio for one period, point in time.

Built on the same ratio engine as the company dashboard and the research note (finsight.analysis.ratios), over
the reader-rule facts known on ``as_of`` (facts_frame), so a screen run "as of 2025-06-30" only sees what had been
filed by then. Also returns a growth-vs-margin map of every company for the same period.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import pandas as pd
from sqlalchemy import Connection

from finsight.analysis.ratios import compute_ratios, peer_table

CRORE = 1e7
MIN_COMPANIES = 20          # a period is offered only when most of the universe has reported it


@dataclass(frozen=True)
class Metric:
    label: str
    unit: str
    scale: float            # stored value * scale = shown value
    higher_is_better: bool = True
    annual_only: bool = False


METRICS: dict[str, Metric] = {
    "revenue": Metric("Revenue", "INR crore", 1 / CRORE),
    "revenue_yoy": Metric("Revenue growth (YoY)", "%", 100),
    "net_profit_yoy": Metric("Net profit growth (YoY)", "%", 100),
    "operating_margin": Metric("Operating (EBIT) margin", "%", 100),
    "net_margin": Metric("Net margin", "%", 100),
    "roe": Metric("Return on equity", "%", 100, annual_only=True),
    "debt_to_equity": Metric("Debt to equity", "x", 1, higher_is_better=False),
}


def ratios_as_of(conn: Connection, d: date) -> pd.DataFrame:
    from finsight.facts import facts_frame

    return compute_ratios(facts_frame(conn, d, None, None, consolidated=None))


def periods(ratios: pd.DataFrame, n: int = 4) -> list[dict]:
    """The latest ``n`` annual and quarterly periods that at least MIN_COMPANIES companies have reported."""
    out = []
    a = ratios[ratios.period_type == "annual"].groupby("fiscal_year").symbol.nunique()
    for fy in sorted(a[a >= MIN_COMPANIES].index, reverse=True)[:n]:
        out.append({"key": f"annual:{int(fy)}", "label": f"FY{int(fy)}"})
    q = ratios[ratios.period_type == "quarter"].groupby(["fiscal_year", "fiscal_quarter"]).symbol.nunique()
    for fy, fq in sorted(q[q >= MIN_COMPANIES].index, reverse=True)[:n]:
        out.append({"key": f"quarter:{int(fy)}:{int(fq)}", "label": f"Q{int(fq)} FY{int(fy)}"})
    return out


def _parse_period(key: str) -> tuple[str, int, int | None]:
    kind, *rest = key.split(":")
    if kind == "annual" and len(rest) == 1:
        return "annual", int(rest[0]), None
    if kind == "quarter" and len(rest) == 2:
        return "quarter", int(rest[0]), int(rest[1])
    raise ValueError(f"bad period {key!r}: use annual:YYYY or quarter:YYYY:Q")


def _num(v, scale: float) -> float | None:
    return None if v is None or pd.isna(v) else round(float(v) * scale, 2)


def screen(ratios: pd.DataFrame, companies: pd.DataFrame, metric: str, period: str | None = None) -> dict:
    """``companies``: symbol, name, segment. ``period``: a key from periods(); default = the latest annual one."""
    if metric not in METRICS:
        raise ValueError(f"unknown metric {metric!r}; choose from {', '.join(METRICS)}")
    m = METRICS[metric]
    offered = periods(ratios)
    if not offered:
        return {"metric": metric, "rows": [], "periods": [], "note": "No period has enough companies reported."}
    period = period or next((p["key"] for p in offered if p["key"].startswith("annual")), offered[0]["key"])
    ptype, fy, fq = _parse_period(period)
    if m.annual_only and ptype != "annual":
        raise ValueError(f"{m.label} is computed for full years only")

    segments = dict(zip(companies.symbol, companies.segment))
    names = dict(zip(companies.symbol, companies.name))
    sel = ratios[(ratios.period_type == ptype) & (ratios.fiscal_year == fy)]
    if fq is not None:
        sel = sel[sel.fiscal_quarter == fq]
    table = peer_table(sel, segments, metric, ptype, fy, fq, m.higher_is_better) if metric in sel else pd.DataFrame()
    rows = [{"symbol": r.symbol, "name": names.get(r.symbol, r.symbol), "segment": r.segment,
             "value": _num(getattr(r, metric), m.scale), "rank": int(r.rank_overall),
             "rank_in_segment": int(r.rank_in_segment), "segment_median": _num(r.segment_median, m.scale)}
            for r in table.itertuples()]
    ranked = {r["symbol"] for r in rows}
    missing = sorted(set(companies.symbol) - ranked)

    growth = "revenue_yoy"
    margin = "operating_margin"
    scatter = [{"symbol": r.symbol, "name": names.get(r.symbol, r.symbol), "segment": segments.get(r.symbol),
                "revenue_growth": _num(getattr(r, growth, None), 100),
                "operating_margin": _num(getattr(r, margin, None), 100),
                "revenue_cr": _num(getattr(r, "revenue", None), 1 / CRORE)}
               for r in sel.itertuples()]
    scatter = [s for s in scatter if None not in (s["revenue_growth"], s["operating_margin"], s["revenue_cr"])]
    label = next((p["label"] for p in offered if p["key"] == period),
                 f"Q{fq} FY{fy}" if fq else f"FY{fy}")
    return {"metric": metric, "label": m.label, "unit": m.unit, "higher_is_better": m.higher_is_better,
            "period": period, "period_label": label, "periods": offered,
            "metrics": {k: v.label for k, v in METRICS.items()},
            "rows": rows, "missing": missing, "scatter": scatter,
            "note": "Ratio engine over exchange XBRL figures cross-checked against the annual reports, as known on "
                    "the date shown. Operating margin uses EBIT = PBT + finance cost - other income - exceptional "
                    "items; for exchanges, depositories and fintechs it is not comparable with IT services."}
