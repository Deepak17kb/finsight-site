"""Ratio engine: margins, returns, leverage, growth and peer ranks.

Input is the long frame from ``finsight.facts.facts_frame`` (one row per
symbol/metric/period). Everything here is a pure function of that frame, so
ratios inherit its point-in-time guarantee: build the frame ``as_of`` a date
and every ratio is "as known on that date".

Division by zero or a missing input gives NaN, never a made-up value.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from finsight.fiscal import previous_quarter

PERIOD_KEY = ["symbol", "period_type", "fiscal_year", "fiscal_quarter"]


_ANNUAL_Q = 0  # internal stand-in for "no quarter" (pivot/groupby drop NaN keys)


def _wide(facts: pd.DataFrame) -> pd.DataFrame:
    df = facts.copy()
    df["fiscal_quarter"] = pd.to_numeric(df["fiscal_quarter"]).fillna(_ANNUAL_Q).astype(int)
    df["fiscal_year"] = df["fiscal_year"].astype(int)
    wide = df.pivot_table(index=PERIOD_KEY, columns="metric", values="value", aggfunc="first")
    wide.columns.name = None
    return wide.reset_index()


def _restore_quarter(wide: pd.DataFrame) -> pd.DataFrame:
    wide["fiscal_quarter"] = wide["fiscal_quarter"].replace(_ANNUAL_Q, pd.NA).astype("Int64")
    return wide


def to_wide(facts: pd.DataFrame) -> pd.DataFrame:
    """One row per symbol/period, one column per metric (annual rows: fiscal_quarter = <NA>)."""
    if facts.empty:
        return pd.DataFrame(columns=PERIOD_KEY)
    return _restore_quarter(_wide(facts))


def _div(a: pd.Series, b: pd.Series) -> pd.Series:
    a = a.astype("float64")
    b = b.astype("float64")
    return a.div(b.where(b != 0))


def _col(df: pd.DataFrame, name: str) -> pd.Series:
    return df[name] if name in df.columns else pd.Series(np.nan, index=df.index)


def _prior_key(row: pd.Series, kind: str) -> tuple:
    # Works on the internal frame, where annual rows have fiscal_quarter == _ANNUAL_Q.
    fy, fq = int(row["fiscal_year"]), int(row["fiscal_quarter"])
    if kind == "yoy":
        return (row["symbol"], row["period_type"], fy - 1, fq)
    if kind == "qoq":
        if row["period_type"] != "quarter":
            return (None, None, None, None)
        pfy, pfq = previous_quarter(fy, fq)
        return (row["symbol"], "quarter", pfy, pfq)
    raise ValueError(kind)


def _lookup_prior(wide: pd.DataFrame, metric: str, kind: str) -> pd.Series:
    idx = wide.set_index(PERIOD_KEY)[metric]
    keys = wide.apply(lambda r: _prior_key(r, kind), axis=1)
    return pd.Series([idx.get(k, np.nan) for k in keys], index=wide.index, dtype="float64")


def compute_ratios(facts: pd.DataFrame) -> pd.DataFrame:
    """Wide frame of inputs plus derived ratios.

    Added columns:
      operating_margin = ebit / revenue
      ebitda_margin    = ebitda / revenue
      net_margin       = net_profit / revenue
      debt_to_equity   = total_debt / total_equity
      roe              = net_profit / average(total_equity, prior FY total_equity)   [annual only]
      revenue_yoy, net_profit_yoy, ebit_yoy        growth vs same period a year earlier
      revenue_qoq, net_profit_qoq                  growth vs previous quarter [quarters only]
    """
    if facts.empty:
        return pd.DataFrame(columns=PERIOD_KEY)
    wide = _wide(facts)
    # XBRL has no EBIT line. Operating EBIT (how Indian IT firms report
    # operating margin) = PBT + finance costs - other income - exceptional
    # items. A missing exceptional-items figure is read as "none reported".
    derived_ebit = (
        _col(wide, "profit_before_tax").astype("float64")
        + _col(wide, "finance_cost").astype("float64")
        - _col(wide, "other_income").astype("float64")
        - _col(wide, "exceptional_items").astype("float64").fillna(0.0)
    )
    wide["ebit"] = _col(wide, "ebit").astype("float64").fillna(derived_ebit)
    wide["ebitda"] = _col(wide, "ebitda").astype("float64").fillna(
        wide["ebit"] + _col(wide, "depreciation").astype("float64")
    )
    rev = _col(wide, "revenue")
    wide["operating_margin"] = _div(_col(wide, "ebit"), rev)
    wide["ebitda_margin"] = _div(_col(wide, "ebitda"), rev)
    wide["net_margin"] = _div(_col(wide, "net_profit"), rev)
    wide["debt_to_equity"] = _div(_col(wide, "total_debt"), _col(wide, "total_equity"))

    if "total_equity" in wide.columns:
        prior_equity = _lookup_prior(wide, "total_equity", "yoy")
        avg_equity = (wide["total_equity"].astype("float64") + prior_equity) / 2
        roe = _div(_col(wide, "net_profit"), avg_equity)
        wide["roe"] = roe.where(wide["period_type"] == "annual")
    else:
        wide["roe"] = np.nan

    for metric in ("revenue", "net_profit", "ebit"):
        if metric in wide.columns:
            prior = _lookup_prior(wide, metric, "yoy")
            wide[f"{metric}_yoy"] = _div(wide[metric].astype("float64") - prior, prior.abs())
    for metric in ("revenue", "net_profit"):
        if metric in wide.columns:
            prior = _lookup_prior(wide, metric, "qoq")
            wide[f"{metric}_qoq"] = _div(wide[metric].astype("float64") - prior, prior.abs())
    wide = wide.sort_values(PERIOD_KEY).reset_index(drop=True)
    return _restore_quarter(wide)


def peer_table(
    ratios: pd.DataFrame,
    segments: dict[str, str],
    metric: str,
    period_type: str,
    fiscal_year: int,
    fiscal_quarter: int | None = None,
    higher_is_better: bool = True,
) -> pd.DataFrame:
    """Rank companies on one ratio for one period, overall and within segment."""
    sel = (ratios["period_type"] == period_type) & (ratios["fiscal_year"] == fiscal_year)
    if fiscal_quarter is not None:
        sel &= ratios["fiscal_quarter"] == fiscal_quarter
    out = ratios.loc[sel, ["symbol", metric]].dropna().copy()
    out["segment"] = out["symbol"].map(segments)
    asc = not higher_is_better
    out["rank_overall"] = out[metric].rank(ascending=asc, method="min").astype(int)
    out["rank_in_segment"] = out.groupby("segment")[metric].rank(ascending=asc, method="min").astype(int)
    out["segment_median"] = out.groupby("segment")[metric].transform("median")
    return out.sort_values("rank_overall").reset_index(drop=True)
