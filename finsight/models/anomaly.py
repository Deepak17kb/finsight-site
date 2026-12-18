"""Phase 3: anomaly detector on quarterly statement movements (IsolationForest, scikit-learn).

Each row is one company-quarter, described by how its lines moved: QoQ and YoY change of revenue,
employee cost, other income, PBT, plus margin change. Changes are computed per company, so a
large firm is not "anomalous" for being large. The score ranks quarters to look at; it is not a
claim that anything is wrong. Uses the current headline view (a review tool, not a predictor).
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest
from sqlalchemy import text

LINES = ["revenue", "employee_cost", "other_income", "profit_before_tax"]


def movements(conn) -> pd.DataFrame:
    df = pd.read_sql(text("""SELECT symbol, metric, fiscal_year, fiscal_quarter, value::float8 AS value
        FROM headline_facts(current_date, 'headline', NULL, :m) WHERE period_type = 'quarter'"""), conn,
                     params={"m": LINES})
    w = df.pivot_table(index=["symbol", "fiscal_year", "fiscal_quarter"], columns="metric", values="value").reset_index()
    w = w.sort_values(["symbol", "fiscal_year", "fiscal_quarter"])
    w["i"] = w["fiscal_year"] * 4 + w["fiscal_quarter"]
    feats = []
    for _, g in w.groupby("symbol"):
        g = g.set_index("i").reindex(range(g["i"].min(), g["i"].max() + 1))   # gaps stay gaps
        for m in LINES:
            g[f"{m}_qoq"] = _chg(g[m], g[m].shift(1))
            g[f"{m}_yoy"] = _chg(g[m], g[m].shift(4))
        g["pbt_margin_chg"] = g["profit_before_tax"] / g["revenue"] - (g["profit_before_tax"] / g["revenue"]).shift(1)
        feats.append(g.dropna(subset=["symbol"]).reset_index())
    return pd.concat(feats, ignore_index=True)


def _chg(a: pd.Series, b: pd.Series) -> pd.Series:
    """Signed change scaled by the size of the base (works for negative bases), clipped."""
    return ((a - b) / b.abs().replace(0, np.nan)).clip(-5, 5)


FEATURES = [f"{m}_{k}" for m in LINES for k in ("qoq", "yoy")] + ["pbt_margin_chg"]


def score(df: pd.DataFrame, contamination: float = 0.03, seed: int = 0) -> pd.DataFrame:
    x = df.dropna(subset=FEATURES).copy()
    f = IsolationForest(n_estimators=300, contamination=contamination, random_state=seed).fit(x[FEATURES])
    x["anomaly_score"] = -f.score_samples(x[FEATURES])
    x["flagged"] = f.predict(x[FEATURES]) == -1
    return x.sort_values("anomaly_score", ascending=False)
