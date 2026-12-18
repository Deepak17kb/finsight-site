"""Daily prices from yfinance -> local CSV cache -> prices table.

Idempotent: the normalised frame is hashed (SHA-256); if it matches the last
successful load for that symbol, the DB write is skipped. Upserts only touch
rows whose values actually changed.
"""

from __future__ import annotations

import io
import logging
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
from sqlalchemy import Connection, text

from finsight.config import CACHE_DIR
from finsight.ingest.runs import last_ok_sha, record_run, sha256_bytes

log = logging.getLogger(__name__)

LOADER = "prices"
PRICE_COLUMNS = ["symbol", "date", "open", "high", "low", "close", "adj_close", "volume"]
DEFAULT_START = date(2016, 4, 1)  # start of FY2017: ten fiscal years of history
_RENAME = {"Open": "open", "High": "high", "Low": "low", "Close": "close", "Adj Close": "adj_close", "Volume": "volume"}


class NoPriceData(RuntimeError):
    pass


def normalize_yf(raw: pd.DataFrame, symbol: str) -> pd.DataFrame:
    """Turn a yfinance download (flat or MultiIndex columns) into PRICE_COLUMNS."""
    df = raw.copy()
    if isinstance(df.columns, pd.MultiIndex):
        # yfinance >= 0.2.48 returns (Price, Ticker) even for a single ticker.
        df.columns = df.columns.get_level_values(0)
    df = df.rename(columns=_RENAME)
    if "close" not in df.columns:
        raise NoPriceData(f"{symbol}: no Close column in yfinance data")
    for col in ("open", "high", "low", "adj_close", "volume"):
        if col not in df.columns:
            df[col] = np.nan
    df.index = pd.to_datetime(df.index)
    if df.index.tz is not None:
        df.index = df.index.tz_localize(None)
    df = df.dropna(subset=["close"])
    out = pd.DataFrame(
        {
            "symbol": symbol,
            "date": df.index.date,
            "open": df["open"].astype("float64").round(4).to_numpy(),
            "high": df["high"].astype("float64").round(4).to_numpy(),
            "low": df["low"].astype("float64").round(4).to_numpy(),
            "close": df["close"].astype("float64").round(4).to_numpy(),
            "adj_close": df["adj_close"].astype("float64").round(4).to_numpy(),
            "volume": pd.array(df["volume"].astype("float64").round(0), dtype="Int64"),
        }
    )
    out = out.drop_duplicates(subset=["date"], keep="last").sort_values("date").reset_index(drop=True)
    if out.empty:
        raise NoPriceData(f"{symbol}: yfinance returned no rows")
    return out


def frame_sha256(df: pd.DataFrame) -> str:
    buf = io.StringIO()
    df[PRICE_COLUMNS].to_csv(buf, index=False, lineterminator="\n")
    return sha256_bytes(buf.getvalue().encode("utf-8"))


def _cache_path(cache_dir: Path, yf_ticker: str) -> Path:
    safe = yf_ticker.replace("^", "IDX_").replace(".", "_")
    return cache_dir / "prices" / f"{safe}.csv"


def read_cache(path: Path) -> pd.DataFrame:
    df = pd.read_csv(path, parse_dates=["date"])
    df["date"] = df["date"].dt.date
    df["volume"] = df["volume"].astype("Int64")
    return df


def fetch_prices(
    symbol: str,
    yf_ticker: str,
    start: date = DEFAULT_START,
    cache_dir: Path = CACHE_DIR,
    max_age: timedelta = timedelta(hours=20),
    refresh: bool = False,
    retries: int = 3,
) -> pd.DataFrame:
    """Normalised daily prices, from the local cache when it is fresh enough."""
    path = _cache_path(cache_dir, yf_ticker)
    if path.exists() and not refresh:
        age = datetime.now() - datetime.fromtimestamp(path.stat().st_mtime)
        if age < max_age:
            return read_cache(path)

    import yfinance as yf

    last_err: Exception | None = None
    for attempt in range(1, retries + 1):
        try:
            raw = yf.download(
                yf_ticker, start=start.isoformat(), auto_adjust=False,
                progress=False, actions=False, threads=False,
            )
            df = normalize_yf(raw, symbol)
            path.parent.mkdir(parents=True, exist_ok=True)
            df.to_csv(path, index=False, lineterminator="\n")
            return df
        except NoPriceData as e:
            # yfinance also returns an empty frame ("possibly delisted") on a passing glitch: TECHM.NS did on
            # 2026-12-09 and worked a minute later. A truly dead ticker still fails after the retries.
            if attempt == retries:
                raise
            log.warning("%s: attempt %d returned no data: %s", yf_ticker, attempt, e)
            time.sleep(3 * attempt)
        except Exception as e:  # network / rate limit
            last_err = e
            log.warning("%s: attempt %d failed: %s", yf_ticker, attempt, e)
            time.sleep(2 * attempt)
    raise RuntimeError(f"{yf_ticker}: download failed after {retries} attempts: {last_err}")


_UPSERT = text(
    """
    INSERT INTO prices (symbol, date, open, high, low, close, adj_close, volume, source)
    VALUES (:symbol, :date, :open, :high, :low, :close, :adj_close, :volume, 'yfinance')
    ON CONFLICT (symbol, date) DO UPDATE SET
        open = excluded.open, high = excluded.high, low = excluded.low,
        close = excluded.close, adj_close = excluded.adj_close,
        volume = excluded.volume, fetched_at = now()
    WHERE (prices.open, prices.high, prices.low, prices.close, prices.adj_close, prices.volume)
          IS DISTINCT FROM
          (excluded.open, excluded.high, excluded.low, excluded.close, excluded.adj_close, excluded.volume)
    """
)


def _records(df: pd.DataFrame) -> list[dict]:
    clean = df[PRICE_COLUMNS].astype(object).where(df[PRICE_COLUMNS].notna(), None)
    return clean.to_dict("records")


def load_prices(conn: Connection, df: pd.DataFrame, symbol: str) -> tuple[str, int]:
    """Upsert one symbol's prices. Returns (status, rows_written)."""
    sha = frame_sha256(df)
    if last_ok_sha(conn, LOADER, symbol) == sha:
        # Only trust the hash if the rows are actually still there (they are
        # deleted when a company is dropped; it may be re-added later).
        in_db = conn.execute(
            text("SELECT count(*) FROM prices WHERE symbol = :s"), {"s": symbol}
        ).scalar_one()
        if in_db == len(df):
            record_run(conn, LOADER, symbol, "skipped_unchanged", sha, 0)
            return "skipped_unchanged", 0
    written = 0
    records = _records(df)
    for i in range(0, len(records), 1000):
        result = conn.execute(_UPSERT, records[i : i + 1000])
        written += max(result.rowcount, 0)
    record_run(
        conn, LOADER, symbol, "ok", sha, written,
        {"rows_in_frame": len(df), "first_date": str(df["date"].min()), "last_date": str(df["date"].max())},
    )
    return "ok", written
