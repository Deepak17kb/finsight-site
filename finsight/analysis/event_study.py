"""Event study around quarterly results (Phase 4): market model vs NIFTY IT, cumulative abnormal returns.

Method (MacKinlay 1997, "Event Studies in Economics and Finance"):
  - returns: daily simple returns of adjusted close (prices_clean); market = NIFTY IT index;
  - day 0 = the first trading day on or after the event date. The event date is the day the results were first
    published on NSE (min known_at of the quarter's XBRL revenue). Many companies announce after the close, so
    the reaction can fall on day 0 or day +1; the main window [-1, +1] covers both;
  - market model r_i = a + b * r_m fitted by OLS on trading days [-250, -21] (at least MIN_EST days), i.e. only
    on prices from before the event;
  - AR_t = r_i,t - (a + b * r_m,t); CAR over a window = sum of AR; t = CAR / (sigma * sqrt(L)), where sigma is
    the residual standard deviation of the estimation fit and L the window length (estimation error ignored).

All figures come from the database; nothing here is typed by hand.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

import numpy as np
import pandas as pd
import statsmodels.api as sm
from sqlalchemy import text
from sqlalchemy.engine import Connection

MARKET = "NIFTY_IT"
EST_WINDOW = (-250, -21)
MIN_EST = 120
WINDOWS = {"car_m1_p1": (-1, 1), "car_0_p1": (0, 1), "car_p2_p10": (2, 10), "car_m10_m2": (-10, -2)}


@dataclass
class EventStudy:
    symbol: str
    event_date: date
    day0: date
    alpha: float
    beta: float
    sigma: float
    n_est: int
    car: dict[str, float] = field(default_factory=dict)
    t: dict[str, float] = field(default_factory=dict)
    ar: dict[int, float] = field(default_factory=dict)        # day offset -> abnormal return


def returns(conn: Connection, symbols: list[str]) -> pd.DataFrame:
    """Daily simple returns (columns = symbols), from prices_clean adjusted closes."""
    px = pd.read_sql(text("SELECT symbol, date, adj_close FROM prices_clean WHERE symbol = ANY(:s) "
                          "AND adj_close IS NOT NULL"), conn, params={"s": symbols}, parse_dates=["date"])
    wide = px.pivot(index="date", columns="symbol", values="adj_close").sort_index()
    return wide.pct_change(fill_method=None)


def study(rets: pd.DataFrame, symbol: str, event_date: date, market: str = MARKET) -> EventStudy | None:
    """One event. None if the stock has too little history before the event or no prices around it."""
    pair = rets[[symbol, market]].dropna()
    pos = pair.index.searchsorted(pd.Timestamp(event_date))          # first trading day on/after the event
    if pos >= len(pair):
        return None
    lo, hi = pos + EST_WINDOW[0], pos + EST_WINDOW[1]
    est = pair.iloc[max(lo, 0):max(hi + 1, 0)]
    last = max(w[1] for w in WINDOWS.values())
    if len(est) < MIN_EST or pos + last >= len(pair) or pos + min(w[0] for w in WINDOWS.values()) < 0:
        return None
    fit = sm.OLS(est[symbol].to_numpy(), sm.add_constant(est[market].to_numpy())).fit()
    a, b = map(float, fit.params)
    sigma = float(np.sqrt(fit.scale))
    first = min(w[0] for w in WINDOWS.values())
    win = pair.iloc[pos + first:pos + last + 1]
    ar = win[symbol].to_numpy() - (a + b * win[market].to_numpy())
    ar_by_day = {first + i: float(v) for i, v in enumerate(ar)}
    ev = EventStudy(symbol, event_date, pair.index[pos].date(), a, b, sigma, len(est), ar=ar_by_day)
    for name, (s, e) in WINDOWS.items():
        car = sum(ar_by_day[d] for d in range(s, e + 1))
        ev.car[name] = car
        ev.t[name] = car / (sigma * np.sqrt(e - s + 1)) if sigma > 0 else float("nan")
    return ev


def results_events(conn: Connection, symbols: list[str] | None = None) -> pd.DataFrame:
    """One row per company-quarter: the day its results were first published, and growth as known that day.

    growth_yoy: the quarter's revenue YoY growth; accel: growth_yoy minus the previous quarter's YoY growth, both
    read as known on the event date (point in time). accel is a no-consensus proxy for a growth surprise."""
    from finsight.models.prediction import _facts, _idx, _yoy      # point-in-time reader + merger breaks

    q = pd.read_sql(text("""
        SELECT symbol, fiscal_year, fiscal_quarter, min(known_at) AS event_date
        FROM financial_facts
        WHERE source = 'xbrl' AND period_type = 'quarter' AND metric = 'revenue'
          AND (CAST(:syms AS text[]) IS NULL OR symbol = ANY(CAST(:syms AS text[])))
        GROUP BY 1, 2, 3 ORDER BY 1, 4"""), conn, params={"syms": symbols}, parse_dates=["event_date"])
    rows = []
    for r in q.itertuples():
        d = r.event_date.date()
        f = _facts(conn, d, r.symbol)
        i = _idx(r.fiscal_year, r.fiscal_quarter)
        g, gp = _yoy(f, i, r.symbol), _yoy(f, i - 1, r.symbol)
        rows.append({"symbol": r.symbol, "fiscal_year": r.fiscal_year, "fiscal_quarter": r.fiscal_quarter,
                     "event_date": d, "growth_yoy": g, "accel": (g - gp) if g is not None and gp is not None else None})
    return pd.DataFrame(rows)


def results_reactions(conn: Connection, symbols: list[str] | None = None) -> pd.DataFrame:
    """Event study for every results publication (all companies by default). The Model Agent's tool."""
    ev = results_events(conn, symbols)
    rets = returns(conn, sorted(set(ev["symbol"])) + [MARKET])
    out = []
    for r in ev.itertuples():
        if r.symbol not in rets.columns:
            continue
        s = study(rets, r.symbol, r.event_date)
        if s is None:
            continue
        out.append({"symbol": r.symbol, "fiscal_year": r.fiscal_year, "fiscal_quarter": r.fiscal_quarter,
                    "event_date": r.event_date, "day0": s.day0, "beta": s.beta, "sigma": s.sigma,
                    "growth_yoy": r.growth_yoy, "accel": r.accel,
                    **s.car, **{f"t_{k}": v for k, v in s.t.items()}})
    return pd.DataFrame(out)
