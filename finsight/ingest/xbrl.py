"""NSE XBRL financial results -> financial_facts (source='xbrl').

Two NSE listings are combined:
  * legacy results API (`corporates-financial-results`, up to ~Q3 FY2025)
  * SEBI Integrated Filing API (`integrated-filing-results`, 2025 onward)
Both link to raw XBRL instance documents that use the same element names
(in-bse-fin / in-capmkt taxonomies), so one parser handles both.

Rules:
  * known_at = NSE broadcast date of the filing (when it became public).
  * Filings are applied oldest first, so a later filing that reports a
    different figure for an old period is recorded as a restatement.
  * Only dimensionless contexts are read (no segment breakdowns).
  * 3-month duration -> quarter fact; 12-month Apr..Mar duration -> annual
    fact; other durations (6/9-month YTD) are skipped. Instants map to the
    period ending that day (31 Mar -> annual).
  * Consolidated filings preferred; a standalone filing is used only for a
    period with no consolidated filing (companies without subsidiaries).

See docs/decisions.md ADR-004.
"""

from __future__ import annotations

import logging
import re
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

import requests
from sqlalchemy import Connection

from finsight.config import DATA_DIR
from finsight.facts import Fact, UpsertResult, upsert_fact
from finsight.fiscal import fiscal_quarter_of, fiscal_year_of
from finsight.ingest.runs import last_ok_sha, record_run, sha256_bytes

log = logging.getLogger(__name__)

LOADER = "xbrl"
XI = "{http://www.xbrl.org/2003/instance}"
NSE = "https://www.nseindia.com/api"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/130.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Referer": "https://www.nseindia.com/companies-listing/corporate-filings-financial-results",
}
MIN_PERIOD_END = date(2016, 6, 30)  # FY2017 onward, same window as prices

# XBRL element -> canonical metric (finsight/metrics.py). First match wins for
# EPS (continuing+discontinued preferred over continuing-only).
DURATION_MAP: dict[str, str] = {
    "RevenueFromOperations": "revenue",
    "OtherIncome": "other_income",
    "Income": "total_income",
    "EmployeeBenefitExpense": "employee_cost",
    "Expenses": "total_expenses",
    "FinanceCosts": "finance_cost",
    "DepreciationDepletionAndAmortisationExpense": "depreciation",
    "ExceptionalItemsBeforeTax": "exceptional_items",
    "ProfitBeforeTax": "profit_before_tax",
    "TaxExpense": "tax_expense",
    "ProfitLossForPeriod": "net_profit",
    "ProfitOrLossAttributableToOwnersOfParent": "net_profit_owners",
}
EPS_MAP: dict[str, list[str]] = {
    "eps_basic": [
        "BasicEarningsLossPerShareFromContinuingAndDiscontinuedOperations",
        "BasicEarningsLossPerShareFromContinuingOperations",
    ],
    "eps_diluted": [
        "DilutedEarningsLossPerShareFromContinuingAndDiscontinuedOperations",
        "DilutedEarningsLossPerShareFromContinuingOperations",
    ],
}
INSTANT_MAP: dict[str, str] = {
    "Assets": "total_assets",
    "Equity": "total_equity",
    "EquityAttributableToOwnersOfParent": "equity_owners",
    "CashAndCashEquivalents": "cash_and_equivalents",
}
DEBT_PARTS = ("BorrowingsNoncurrent", "BorrowingsCurrent")


@dataclass(frozen=True)
class Filing:
    symbol: str
    url: str
    broadcast: date
    consolidated: bool
    period_end: date
    listing: str  # "legacy" | "integrated"


# ----------------------------------------------------------------- listing --

def _d(s: str, fmt: str) -> date:
    return datetime.strptime(s.strip(), fmt).date()


def parse_legacy_rows(symbol: str, rows: list[dict]) -> list[Filing]:
    out = []
    for r in rows:
        url = (r.get("xbrl") or "").strip()
        if not url.endswith(".xml") or not r.get("broadCastDate") or not r.get("toDate"):
            continue
        out.append(Filing(
            symbol=symbol, url=url,
            broadcast=_d(r["broadCastDate"][:11], "%d-%b-%Y"),
            consolidated=(r.get("consolidated") or "").strip().lower() == "consolidated",
            period_end=_d(r["toDate"], "%d-%b-%Y"),
            listing="legacy",
        ))
    return out


def parse_integrated_rows(symbol: str, rows: list[dict]) -> list[Filing]:
    out = []
    for r in rows:
        url = (r.get("xbrl") or "").strip()
        if not url.endswith(".xml") or not r.get("broadcast_Date") or not r.get("qe_Date"):
            continue
        out.append(Filing(
            symbol=symbol, url=url,
            broadcast=_d(r["broadcast_Date"][:11], "%d-%b-%Y"),
            consolidated=(r.get("consolidated") or "").strip().lower() == "consolidated",
            period_end=datetime.strptime(r["qe_Date"].strip().title(), "%d-%b-%Y").date(),
            listing="integrated",
        ))
    return out


def select_filings(filings: list[Filing], min_end: date = MIN_PERIOD_END) -> list[Filing]:
    """Drop old periods; keep consolidated, or standalone where no consolidated exists; oldest first."""
    filings = [f for f in filings if f.period_end >= min_end]
    consolidated_periods = {f.period_end for f in filings if f.consolidated}
    keep = [f for f in filings if f.consolidated or f.period_end not in consolidated_periods]
    unique = {f.url: f for f in keep}.values()
    return sorted(unique, key=lambda f: (f.broadcast, f.period_end, f.url))


def list_filings(symbol: str, session: requests.Session | None = None) -> list[Filing]:
    s = session or _session()
    filings: list[Filing] = []
    for period in ("Quarterly", "Annual"):
        r = s.get(f"{NSE}/corporates-financial-results",
                  params={"index": "equities", "symbol": symbol, "period": period}, timeout=60)
        r.raise_for_status()
        filings += parse_legacy_rows(symbol, r.json())
    seen: set[str] = set()
    for page in range(1, 50):
        r = s.get(f"{NSE}/integrated-filing-results",
                  params={"symbol": symbol, "type": "Integrated Filing- Financials", "page": page}, timeout=60)
        r.raise_for_status()
        body = r.json()
        rows = [x for x in body.get("data", []) if x.get("seq_Id") not in seen]
        if not rows:
            break
        seen.update(x.get("seq_Id") for x in rows)
        filings += parse_integrated_rows(symbol, rows)
        if len(seen) >= int(body.get("totalCount") or 0):
            break
    return filings


def _session() -> requests.Session:
    s = requests.Session()
    s.headers.update(HEADERS)
    return s


# ----------------------------------------------------------------- parsing --

def _num(text: str | None) -> Decimal | None:
    if text is None or not text.strip():
        return None
    try:
        return Decimal(text.strip())
    except InvalidOperation:
        return None


def _months(start: date, end: date) -> int:
    return (end.year - start.year) * 12 + end.month - start.month + 1


def _period_for_duration(start: date, end: date) -> tuple[str, int, int | None] | None:
    m = _months(start, end)
    if m == 3:
        return "quarter", fiscal_year_of(end), fiscal_quarter_of(end)
    if m == 12 and start.month == 4 and start.day == 1 and end.month == 3 and end.day == 31:
        return "annual", end.year, None
    return None


def _period_for_instant(d: date) -> tuple[str, int, int | None]:
    if d.month == 3 and d.day == 31:
        return "annual", d.year, None
    return "quarter", fiscal_year_of(d), fiscal_quarter_of(d)


@dataclass
class ParsedFact:
    metric: str
    period_type: str
    fiscal_year: int
    fiscal_quarter: int | None
    value: Decimal


PARSER_VERSION = "2"  # part of the change-detection hash: bump to force re-parsing cached files
_HEADLINE_CTX = re.compile(r"^(One|Two|Three|Four|Five|Six)([DI])$")


def _iso(s: str | None) -> date | None:
    try:
        return date.fromisoformat(s.strip()[:10]) if s else None
    except ValueError:
        return None


def parse_instance(xml_bytes: bytes) -> tuple[bool | None, list[ParsedFact]]:
    """Return (consolidated?, facts) from one XBRL instance document.

    NSE files have two known defects, handled here:
      * some legacy files label the full-year context ("FourD") with the
        quarter's dates;
      * older "_WEB" files reference headline contexts ("OneD", "FourD",
        "OneI") that are never defined.
    Each filing also *declares* its periods as facts
    (DateOfStart/EndOfReportingPeriod per context). Declared dates win for
    headline contexts; an undefined "<X>I" instant takes the declared end
    date of "<X>D". Dimensional (segment / line-item) contexts are never read.
    """
    root = ET.fromstring(xml_bytes)
    contexts: dict[str, tuple] = {}
    dimensional: set[str] = set()
    for c in root.iter(XI + "context"):
        cid = c.get("id")
        if c.find(f".//{XI}segment") is not None or c.find(f".//{XI}scenario") is not None:
            dimensional.add(cid)
            continue
        per = c.find(XI + "period")
        if per is None:
            continue
        inst = per.find(XI + "instant")
        if inst is not None:
            d = _iso(inst.text)
            if d:
                contexts[cid] = ("I", d)
        else:
            s, e = _iso(getattr(per.find(XI + "startDate"), "text", None)), _iso(getattr(per.find(XI + "endDate"), "text", None))
            if s and e:
                contexts[cid] = ("D", s, e)

    raw: list[tuple[str, str, str | None]] = []
    declared_start: dict[str, date] = {}
    declared_end: dict[str, date] = {}
    nature = None
    for el in root:
        name, ctx = el.tag.split("}")[-1], el.get("contextRef")
        if ctx is None:
            continue
        if name == "NatureOfReportStandaloneConsolidated" and el.text and nature is None:
            nature = el.text.strip().lower()
        elif name == "DateOfStartOfReportingPeriod" and _iso(el.text):
            declared_start.setdefault(ctx, _iso(el.text))
        elif name == "DateOfEndOfReportingPeriod" and _iso(el.text):
            declared_end.setdefault(ctx, _iso(el.text))
        raw.append((name, ctx, el.text))

    for ctx in set(declared_start) & set(declared_end):
        if ctx not in dimensional and _HEADLINE_CTX.match(ctx):
            contexts[ctx] = ("D", declared_start[ctx], declared_end[ctx])
    for _, ctx, _ in raw:
        m = _HEADLINE_CTX.match(ctx)
        if ctx not in contexts and ctx not in dimensional and m and m.group(2) == "I":
            end = declared_end.get(m.group(1) + "D")
            if end:
                contexts[ctx] = ("I", end)

    # element local-name -> {context id: value}
    values: dict[str, dict[str, Decimal]] = {}
    for name, ctx, text in raw:
        if ctx not in contexts:
            continue
        v = _num(text)
        if v is not None:
            values.setdefault(name, {}).setdefault(ctx, v)

    out: dict[tuple, ParsedFact] = {}

    def put(metric: str, period: tuple | None, v: Decimal) -> None:
        if period is None:
            return
        key = (metric, *period)
        out.setdefault(key, ParsedFact(metric, period[0], period[1], period[2], v))

    for el_name, metric in DURATION_MAP.items():
        for ctx, v in values.get(el_name, {}).items():
            if contexts[ctx][0] == "D":
                put(metric, _period_for_duration(contexts[ctx][1], contexts[ctx][2]), v)
    for metric, candidates in EPS_MAP.items():
        for el_name in candidates:
            for ctx, v in values.get(el_name, {}).items():
                if contexts[ctx][0] == "D":
                    put(metric, _period_for_duration(contexts[ctx][1], contexts[ctx][2]), v)
    for el_name, metric in INSTANT_MAP.items():
        for ctx, v in values.get(el_name, {}).items():
            if contexts[ctx][0] == "I":
                put(metric, _period_for_instant(contexts[ctx][1]), v)
    # total_debt = non-current + current borrowings, only when both are reported
    nc, cur = values.get(DEBT_PARTS[0], {}), values.get(DEBT_PARTS[1], {})
    for ctx in set(nc) & set(cur):
        if contexts[ctx][0] == "I":
            put("total_debt", _period_for_instant(contexts[ctx][1]), nc[ctx] + cur[ctx])

    consolidated = None if nature is None else nature.startswith("consolidated")
    return consolidated, list(out.values())


# ----------------------------------------------------------------- loading --

def cache_path(f: Filing, root: Path = DATA_DIR / "xbrl") -> Path:
    return root / f.symbol / f.url.rsplit("/", 1)[-1]


def fetch_xml(f: Filing, session: requests.Session | None = None, root: Path = DATA_DIR / "xbrl",
              pause: float = 0.4) -> bytes:
    path = cache_path(f, root)
    if path.exists() and path.stat().st_size > 0:
        return path.read_bytes()
    s = session or _session()
    for attempt in range(1, 4):
        try:
            r = s.get(f.url, timeout=90)
            if r.status_code == 200 and r.content.lstrip().startswith(b"<"):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(r.content)
                time.sleep(pause)
                return r.content
            last = f"HTTP {r.status_code}"
        except requests.RequestException as e:
            last = type(e).__name__
        time.sleep(2 * attempt)
    raise RuntimeError(f"{f.url}: download failed ({last})")


def load_filing(conn: Connection, f: Filing, xml_bytes: bytes) -> dict[str, int]:
    """Upsert one filing's facts. Returns counts per UpsertResult (plus 'skipped')."""
    sha = sha256_bytes(xml_bytes + f"|parser={PARSER_VERSION}".encode())
    counts: dict[str, int] = {}
    if last_ok_sha(conn, LOADER, f.url) == sha:
        record_run(conn, LOADER, f.url, "skipped_unchanged", sha, 0)
        return {"skipped": 1}
    consolidated, facts = parse_instance(xml_bytes)
    is_consol = f.consolidated if consolidated is None else consolidated
    for pf in facts:
        try:
            fact = Fact(
                symbol=f.symbol, metric=pf.metric, period_type=pf.period_type,
                fiscal_year=pf.fiscal_year, fiscal_quarter=pf.fiscal_quarter,
                consolidated=is_consol, value=pf.value, known_at=f.broadcast,
                source="xbrl", source_ref=f"{f.url}#sha256={sha[:16]}",
            )
        except ValueError as e:  # e.g. known_at not after period end -> data problem, not ours to fix
            counts["invalid"] = counts.get("invalid", 0) + 1
            log.warning("%s %s: %s", f.symbol, pf.metric, e)
            continue
        res = upsert_fact(conn, fact)
        counts[res.value] = counts.get(res.value, 0) + 1
    written = sum(counts.get(k.value, 0) for k in (UpsertResult.INSERTED, UpsertResult.RESTATED, UpsertResult.BACKDATED))
    record_run(conn, LOADER, f.url, "ok", sha, written,
               {"symbol": f.symbol, "period_end": str(f.period_end), "consolidated": is_consol, **counts})
    return counts
