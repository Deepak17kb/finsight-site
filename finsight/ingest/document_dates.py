"""When each source document became public (point-in-time rule 4).

Best evidence first:
1. ``config/document_dates.yaml``: the exchange filing time, recorded by
   ``scripts/fetch_document_dates.py`` from the cached NSE filing lists.
2. The exchange cover letter printed in the file.
3. The PDF's creation date.
4. A conservative fallback (period end + 120 days for reports; call + 7 days for transcripts).

For a transcript this is the day the *transcript* was published, not the day of the
call: the two are 1 to 6 days apart, and using the call date would let a model see
the text early. The call date is kept separately (``documents.event_date``).
"""

from __future__ import annotations

from datetime import date, timedelta
from functools import lru_cache

import yaml

from finsight.config import CONFIG_DIR

DATES_FILE = CONFIG_DIR / "document_dates.yaml"


@lru_cache(maxsize=1)
def recorded_dates() -> dict[str, dict]:
    if not DATES_FILE.exists():
        return {}
    return (yaml.safe_load(DATES_FILE.read_text(encoding="utf-8")) or {}).get("documents", {})


def recorded_date(symbol: str, file_name: str) -> tuple[date, str] | None:
    r = recorded_dates().get(f"{symbol}/{file_name}")
    return (r["public_on"], r["basis"]) if r else None


def public_date(symbol: str, file_name: str, doc, period_end: date, event: date | None = None) -> tuple[date, str]:
    """(date public, how we know). ``event`` is the call date for transcripts."""
    from finsight.ingest.pdf_financials import publication_date

    rec = recorded_date(symbol, file_name)
    if rec:
        return rec
    d, basis = publication_date(doc, event - timedelta(days=1) if event else period_end)
    if event and (basis.startswith("fallback") or d < event):
        return event + timedelta(days=7), "fallback_call_plus_7d"
    return d, basis
