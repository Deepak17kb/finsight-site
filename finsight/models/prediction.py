"""Phase 3: point-in-time model of next-quarter revenue growth, with conformal intervals.

Task. On the day a company publishes quarter t (its `known_at`), predict the YoY revenue
growth of quarter t+1. Every feature is read with `headline_facts(D)` for that day D, so
restatements published later never leak in (rule 4). Prices are read up to D-1.
The target is quarter t+1's growth as first published.

Baseline: "growth stays the same" (next YoY = this quarter's YoY).
Splits are by prediction date only (train < calibration < test); see `split`.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

import numpy as np
import pandas as pd
from sqlalchemy import text

METRICS = ["revenue", "employee_cost", "profit_before_tax", "other_income", "finance_cost", "depreciation"]
FEATURES = ["yoy", "yoy_lag1", "yoy_lag2", "qoq", "op_margin", "op_margin_chg_yoy", "employee_ratio",
            "ret_63d", "rel_ret_63d", "q4_next", "growth_vol"]
# First quarter reported on a new basis after a merger. Growth between a quarter before and one on/after
# this boundary compares different companies, so it is treated as missing. LTM: Q1-Q2 FY23 are LTI-only
# figures, Q3 FY23 onwards the merged LTIMindtree (documented in scripts/check_xbrl.py KNOWN, LTM 2023).
BASIS_BREAKS: dict[str, int] = {"LTM": 2023 * 4 + 2}


def _idx(fy: int, fq: int) -> int:
    return fy * 4 + (fq - 1)


def _facts(conn, d: date, symbol: str) -> dict[int, dict[str, float]]:
    """{quarter index: {metric: value}} as known on day d (consolidated headline reader rules)."""
    rows = conn.execute(text("SELECT metric, fiscal_year, fiscal_quarter, value FROM headline_facts(:d, 'headline', "
                             ":s, :m) WHERE period_type = 'quarter'"), {"d": d, "s": [symbol], "m": METRICS})
    out: dict[int, dict[str, float]] = {}
    for m, fy, fq, v in rows:
        out.setdefault(_idx(fy, fq), {})[m] = float(v)
    return out


def comparable(symbol: str, i: int, j: int) -> bool:
    """False if quarters i and j sit on different sides of a known basis break (e.g. a merger)."""
    b = BASIS_BREAKS.get(symbol)
    return b is None or (min(i, j) < b) == (max(i, j) < b)


def _yoy(f: dict[int, dict[str, float]], i: int, symbol: str = "") -> float | None:
    if not comparable(symbol, i, i - 4):
        return None
    a, b = f.get(i, {}).get("revenue"), f.get(i - 4, {}).get("revenue")
    return a / b - 1 if a and b and b > 0 else None


def _op_margin(q: dict[str, float]) -> float | None:
    if not q.get("revenue") or "profit_before_tax" not in q:
        return None
    op = q["profit_before_tax"] - q.get("other_income", 0) + q.get("finance_cost", 0)
    return op / q["revenue"]


def _ret(px: pd.Series, d: date, days: int = 63) -> float | None:
    s = px[px.index < pd.Timestamp(d)]
    return float(s.iloc[-1] / s.iloc[-1 - days] - 1) if len(s) > days else None


def build_dataset(conn) -> pd.DataFrame:
    """One row per (company, published quarter t) with features as known on its publication day."""
    pubs = conn.execute(text("""SELECT symbol, fiscal_year, fiscal_quarter, min(known_at) AS d
        FROM headline_facts(current_date, 'headline', NULL, ARRAY['revenue'])
        WHERE period_type = 'quarter' GROUP BY 1, 2, 3 ORDER BY 1, 4""")).all()
    px_all = pd.read_sql(text("SELECT symbol, date, adj_close FROM prices_clean"), conn, parse_dates=["date"])
    px = {s: g.set_index("date")["adj_close"].sort_index() for s, g in px_all.groupby("symbol")}
    first_pub = {(s, _idx(fy, fq)): d for s, fy, fq, d in pubs}
    rows = []
    for s, fy, fq, d in pubs:
        i = _idx(fy, fq)
        f = _facts(conn, d, s)
        q = f.get(i, {})
        yoy = _yoy(f, i, s)
        if yoy is None:
            continue
        lags = [_yoy(f, i - k, s) for k in (1, 2, 3, 4)]
        hist = [x for x in [yoy] + lags if x is not None]
        r = {"symbol": s, "fiscal_year": fy, "fiscal_quarter": fq, "pred_date": d,
             "yoy": yoy, "yoy_lag1": lags[0], "yoy_lag2": lags[1],
             # how much this company's growth has been moving lately (std of the last up-to-5 YoY values)
             "growth_vol": float(np.std(hist)) if len(hist) >= 3 else None,
             "qoq": (q["revenue"] / f[i - 1]["revenue"] - 1) if f.get(i - 1, {}).get("revenue") and comparable(s, i, i - 1) else None,
             "op_margin": _op_margin(q),
             "employee_ratio": q.get("employee_cost", np.nan) / q["revenue"] if q.get("revenue") else None,
             "q4_next": int(fq == 3)}
        m0, m4 = r["op_margin"], (_op_margin(f.get(i - 4, {})) if comparable(s, i, i - 4) else None)
        r["op_margin_chg_yoy"] = m0 - m4 if m0 is not None and m4 is not None else None
        r["ret_63d"] = _ret(px[s], d) if s in px else None
        bench = _ret(px["NIFTY_IT"], d) if "NIFTY_IT" in px else None
        r["rel_ret_63d"] = r["ret_63d"] - bench if r["ret_63d"] is not None and bench is not None else None
        # Target: quarter t+1's YoY growth as first published (looked up on its own publication day).
        d_next = first_pub.get((s, i + 1))
        r["target_date"] = d_next
        r["target"] = _yoy(_facts(conn, d_next, s), i + 1, s) if d_next else None
        rows.append(r)
    return pd.DataFrame(rows)


@dataclass(frozen=True)
class Split:
    train_end: date = date(2023, 7, 1)    # prediction dates before this train the model
    calib_end: date = date(2024, 10, 1)   # then calibrate the conformal intervals; later = test


def split(df: pd.DataFrame, s: Split = Split()) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Time-based split. A training row is dropped if its target was published after train_end
    (its label was not yet known), and likewise for calibration (no look-ahead)."""
    df = df.dropna(subset=["target"]).copy()
    pd_ = pd.to_datetime(df["pred_date"]).dt.date
    td = pd.to_datetime(df["target_date"]).dt.date
    train = df[(pd_ < s.train_end) & (td < s.train_end)]
    calib = df[(pd_ >= s.train_end) & (pd_ < s.calib_end) & (td < s.calib_end)]
    test = df[pd_ >= s.calib_end]
    return train, calib, test
