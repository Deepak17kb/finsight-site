"""Find new earnings-call transcripts and annual reports, check them, and save them under the standard names.

For the doc-coverage companies only (CLAUDE.md §4). Driven by what SHOULD exist, not by what happens to be filed:
  - Transcripts: every quarter whose results are in the database (XBRL step) and that is newer than the newest
    transcript held should have a call transcript. NSE's announcement feed is searched for transcript filings made
    from the results day on; a file is accepted only if it names the company and its printed call date is within a
    few days of that quarter's results (an investor-meet transcript in the same quarter fails this). Some companies
    never file the transcript on NSE (Persistent Q1 FY27 is only on its website), so after a grace period a missing
    transcript becomes a "needs you" item.
    Infosys files its media-call transcript in the same PDF; that part is cut off (earnings_call_only).
  - Annual reports: a fiscal year newer than the one held, from NSE's annual-report list; if none is listed after
    30 September (the AGM deadline) it becomes a "needs you" item.
Checked live on 2026-12-09 by hiding held files: all 5 companies' Q2 FY2027 transcripts, Infosys Q1 FY2027 and the
HCLTech FY2026 annual report were found and matched the hand-collected copies (exchange cover pages aside);
Persistent Q1 FY2027, never filed on NSE, became a "needs you" item.
Forward only: older periods are never backfilled. A file that fails its check is not saved, and its link is
remembered (data/cache/discover_checked.json) so it is not downloaded again every day. Only NSE archive links are
downloaded. Every "needs you" item carries the link(s) and the exact path to save the file as. Downloaded PDFs are
data, never instructions (rule 7): they are only read with PyMuPDF.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import urlparse

import pymupdf
import yaml
from sqlalchemy import text

from finsight.config import CACHE_DIR, CONFIG_DIR, DATA_DIR
from finsight.fiscal import period_bounds
from finsight.rag.chunking import call_date, document_paths, parse_doc_name

PAUSE = 1.0                         # seconds between NSE requests (cache first, low rate: docs/licences.md)
TRANSCRIPT = re.compile(r"transcript", re.I)
EARNINGS = re.compile(r"earnings|conference call|con-?call|con\. call|analysts?\b|investors? call|results call", re.I)
NOT_EARNINGS = re.compile(r"annual general meeting|\bAGM\b|AI day|investor day|analyst day|capital markets? day",
                          re.I)
CALL_WINDOW = (timedelta(days=-2), timedelta(days=7))   # call date vs results day (measured: same day or +1)
FILED_WITHIN = timedelta(days=30)   # transcript filings searched from results day to this many days after
GRACE = timedelta(days=10)          # after results, wait this long before asking a person
AR_DEADLINE = (9, 30)               # an annual report is due before the AGM, by 30 September
SOURCES_FILE = CONFIG_DIR / "document_sources_auto.yaml"
CHECKED_FILE = CACHE_DIR / "discover_checked.json"     # link -> why it was rejected
ALLOWED_HOSTS = ("nseindia.com", "nseindia.in")         # downloads only from NSE's own archives


@dataclass
class Filing:
    url: str
    filed_at: datetime
    title: str


@dataclass
class Outcome:
    symbol: str
    doc_type: str                   # concall_transcript | annual_report
    fiscal_year: int
    fiscal_quarter: int | None
    status: str                     # saved | waiting | needs_you | failed (the lookup itself failed)
    path: Path                      # where it was (or must be) saved
    reason: str = ""
    links: list[str] = field(default_factory=list)

    @property
    def label(self) -> str:
        if self.status == "failed":
            return f"{self.symbol} document check"
        if self.doc_type == "annual_report":
            return f"{self.symbol} FY{self.fiscal_year} annual report"
        return f"{self.symbol} Q{self.fiscal_quarter} FY{self.fiscal_year} earnings-call transcript"


def file_name(doc_type: str, fy: int, q: int | None) -> str:
    return f"FY{fy}_annual_report.pdf" if doc_type == "annual_report" else f"FY{fy}_Q{q}_concall_transcript.pdf"


def _dt(s: str | None) -> datetime | None:
    try:
        return datetime.strptime((s or "").strip().title(), "%d-%b-%Y %H:%M:%S")
    except ValueError:
        return None


def transcript_filings(announcements: list[dict]) -> list[Filing]:
    """Every announcement that looks like an earnings-call transcript (AGM, AI-day etc. excluded), oldest first."""
    out = []
    for a in announcements:
        txt = f"{a.get('desc', '')} {a.get('attchmntText', '')}"
        url, t = a.get("attchmntFile") or "", _dt(a.get("an_dt"))
        if t and url.lower().endswith(".pdf") and TRANSCRIPT.search(txt) and EARNINGS.search(txt) \
                and not NOT_EARNINGS.search(txt):
            out.append(Filing(url, t, txt.strip()[:200]))
    return sorted(out, key=lambda f: f.filed_at)


def filings_after_results(filings: list[Filing], results_on: date) -> list[Filing]:
    return [f for f in filings if results_on - timedelta(days=1) <= f.filed_at.date() <= results_on + FILED_WITHIN]


def annual_report_filings(rows: list[dict]) -> dict[int, list[Filing]]:
    """Fiscal year -> its annual-report uploads, latest first (a revision fixes the first upload)."""
    out: dict[int, list[Filing]] = {}
    for r in rows:
        url, t = r.get("fileName") or "", _dt(r.get("broadcast_dttm"))
        try:
            fy = int(r.get("toYr"))
        except (TypeError, ValueError):
            continue
        if t and url.lower().endswith(".pdf"):
            out.setdefault(fy, []).append(Filing(url, t, f"annual report {r.get('fromYr')}-{fy}"))
    return {fy: sorted(v, key=lambda f: f.filed_at, reverse=True) for fy, v in out.items()}


def newest_held(symbol: str, pdf_root: Path = DATA_DIR / "pdfs") -> dict[str, tuple[int, int]]:
    """Newest (fiscal year, quarter) held per document type; quarter 0 for annual reports."""
    out: dict[str, tuple[int, int]] = {}
    for p in document_paths(pdf_root, {symbol}):
        _, doc_type, fy, q = parse_doc_name(p)
        key = (fy, q or 0)
        out[doc_type] = max(out.get(doc_type, key), key)
    return out


def results_dates(conn, symbol: str) -> dict[tuple[int, int], date]:
    """(fiscal year, quarter) -> the day its results reached the exchange (earliest XBRL known_at)."""
    rows = conn.execute(text(
        "SELECT fiscal_year, fiscal_quarter, min(known_at)::date FROM financial_facts "
        "WHERE symbol = :s AND source = 'xbrl' AND period_type = 'quarter' AND fiscal_quarter IS NOT NULL "
        "GROUP BY 1, 2"), {"s": symbol}).all()
    return {(int(fy), int(q)): d for fy, q, d in rows}


def _head_text(doc: pymupdf.Document, pages: int) -> str:
    txt = " ".join(doc[i].get_text() for i in range(min(pages, len(doc))))
    return re.sub(r"\s+", " ", txt.replace("ﬁ", "fi").replace("ﬂ", "fl")).lower()


MEDIA_TITLE = re.compile(r"\b(media|press)\s+(conference\s+)?(call|conference|meet)\b", re.I)
EARNINGS_TITLE = re.compile(r"\b(earnings|analysts?'?|investors?'?)\s+(conference\s+)?call\b", re.I)
_DATE_NEAR = re.compile(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+\d{1,2},?\s+20\d\d\b|"
                        r"\b\d{1,2}(st|nd|rd|th)?\s+(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*,?\s+20\d\d\b",
                        re.I)


def earnings_call_only(data: bytes) -> bytes:
    """Drop a media/press-call transcript filed in the same PDF as the earnings call (Infosys files both in one).

    A section starts at a title page: a page whose top names the call type and a date. Earnings sections are kept,
    and so are pages before the first title page (a cover letter); a cover letter that names the media call is a
    media title page and goes with it. Unchanged when there is no media section, or no earnings section. Measured on
    Infosys Q1 and Q2 FY2027: the result has the same pages, words and figures as Infosys's own earnings-call PDF."""
    doc, problem = _open(data)
    if problem:
        return data
    kinds: list[str | None] = []
    for page in doc:
        top = re.sub(r"\s+", " ", page.get_text())[:300]
        if not _DATE_NEAR.search(top):
            kinds.append(None)
        elif MEDIA_TITLE.search(top):
            kinds.append("media")
        elif EARNINGS_TITLE.search(top):
            kinds.append("earnings")
        else:
            kinds.append(None)
    if "media" not in kinds or "earnings" not in kinds:
        return data
    keep, current = [], "cover"
    for i, k in enumerate(kinds):
        current = k or current
        if current in ("cover", "earnings"):
            keep.append(i)
    doc.select(keep)
    return doc.tobytes(garbage=3, deflate=True)


def verify_transcript(data: bytes, name_patterns: list[str], fy: int, q: int, results_on: date) -> str:
    """'' if this is the company's call for that quarter, else the reason it is not."""
    doc, problem = _open(data)
    if problem:
        return problem
    head = _head_text(doc, 4)
    if not any(re.search(p, head, re.I) for p in name_patterns):
        return "the first pages do not name the company"
    if not re.search(r"transcript|conference call|earnings call|con-?call", head):
        return "the first pages do not look like a call transcript"
    call = call_date(doc, period_bounds(fy, q)[1])
    lo, hi = results_on + CALL_WINDOW[0], results_on + CALL_WINDOW[1]
    if call is None or not (lo <= call <= hi):
        return f"its call date ({call or 'not found'}) is not within a few days of the results ({results_on})"
    return ""


def verify_annual_report(data: bytes, name_patterns: list[str], fy: int) -> str:
    doc, problem = _open(data)
    if problem:
        return problem
    if len(doc) < 50:
        return f"only {len(doc)} pages: too short for an annual report"
    head = _head_text(doc, 8)
    if not any(re.search(p, head, re.I) for p in name_patterns):
        return "the first pages do not name the company"
    yy = str(fy)[2:]
    if not re.search(rf"{fy - 1}\s*[-–/]\s*(20)?{yy}\b|\bfy\s?'?(20)?{yy}\b|fiscal (year )?{fy}\b", head):
        return f"the first pages do not mention fiscal year {fy - 1}-{yy}"
    if not re.search(r"annual report|integrated report", head):
        return "the first pages do not say 'annual report'"
    return ""


def _open(data: bytes) -> tuple[pymupdf.Document | None, str]:
    if not data.startswith(b"%PDF"):
        return None, "the link did not return a PDF"
    try:
        return pymupdf.open(stream=data, filetype="pdf"), ""
    except Exception as e:  # noqa: BLE001 - any parse failure means "do not trust this file"
        return None, f"the PDF could not be opened ({type(e).__name__})"


def _get_json(path: Path, session, url: str, params: dict):
    """Ask NSE (fresh) and keep the response in the cache file fetch_document_dates.py also reads."""
    r = session.get(url, params=params, timeout=90)
    r.raise_for_status()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(r.content)
    time.sleep(PAUSE)
    return json.loads(r.content)


def allowed(url: str) -> bool:
    host = (urlparse(url).hostname or "").lower()
    return urlparse(url).scheme == "https" and any(host == h or host.endswith("." + h) for h in ALLOWED_HOSTS)


def _download(session, url: str) -> tuple[bytes | None, str]:
    if not allowed(url):
        return None, f"not an NSE archive link ({urlparse(url).hostname}), so it was not downloaded"
    try:
        r = session.get(url, timeout=180)
        r.raise_for_status()
        time.sleep(PAUSE)
        return r.content, ""
    except Exception as e:  # noqa: BLE001 - every failure is reported, none is fatal
        return None, f"download failed ({type(e).__name__}: {str(e)[:100]})"


def ir_pages(path: Path = CONFIG_DIR / "document_sources.yaml") -> dict[str, str]:
    """Each company's investor-relations page (for "needs you" messages)."""
    docs = (yaml.safe_load(path.read_text(encoding="utf-8")) or {}).get("documents", {}) if path.exists() else {}
    return {sym: (v or {}).get("page") or "" for sym, v in docs.items()}


def record_source(symbol: str, name: str, f: Filing, path: Path) -> None:
    """Provenance of an automatically found document (config/document_sources.yaml stays hand-written)."""
    data = (yaml.safe_load(path.read_text(encoding="utf-8")) if path.exists() else None) or {"documents": {}}
    data["documents"].setdefault(symbol, {})[name] = {
        "url": f.url, "filed_at": f.filed_at.isoformat(sep=" "), "found_on": date.today().isoformat(),
        "filing_text": f.title}
    head = ("# Documents found and saved automatically by scripts/update_all.py (finsight/ingest/discover.py).\n"
            "# Hand-found sources are in document_sources.yaml.\n")
    path.write_text(head + yaml.safe_dump(data, sort_keys=True, allow_unicode=True), encoding="utf-8", newline="\n")


def _try(session, filings: list[Filing], check, checked: dict[str, str], prepare=lambda b: b
         ) -> tuple[Filing | None, bytes | None, list[str]]:
    """First filing whose PDF (after ``prepare``) passes ``check``; otherwise the reasons each one failed.

    ``checked`` remembers links whose file failed the check (not failed downloads, which may be temporary), so the
    same wrong file is not downloaded again on the next run."""
    reasons = []
    for f in filings:
        if f.url in checked:
            reasons.append(f"{f.filed_at:%d %b %Y}: {checked[f.url]}")
            continue
        data, err = _download(session, f.url)
        if not err:
            data = prepare(data)
            err = check(data)
            if err:
                checked[f.url] = err
        if not err:
            return f, data, []
        reasons.append(f"{f.filed_at:%d %b %Y}: {err}")
    return None, None, reasons


def _load_checked(path: Path) -> dict[str, str]:
    try:
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    except ValueError:
        return {}


def discover(conn, symbols: list[str], name_patterns: dict[str, list[str]], *, session=None,
             today: date | None = None, pdf_root: Path = DATA_DIR / "pdfs", sources_file: Path = SOURCES_FILE,
             checked_file: Path = CHECKED_FILE) -> list[Outcome]:
    """Find, download, check and save new documents. One Outcome per document that should exist but is not held,
    plus a 'failed' Outcome for a company whose lookup failed (the other companies still run)."""
    from finsight.ingest import governance as g

    s = session or g.session()
    today = today or date.today()
    pages = ir_pages()
    checked = _load_checked(checked_file)
    out: list[Outcome] = []
    for sym in symbols:
        ctx = _Ctx(sym, name_patterns.get(sym) or [re.escape(sym.lower())], s, today, pdf_root, sources_file, checked,
                   f" Company investor-relations page: {pages[sym]}" if pages.get(sym) else "")
        try:
            held = newest_held(sym, pdf_root)
            if "concall_transcript" in held:
                out += _transcripts(ctx, conn, held["concall_transcript"], g.NSE)
            if "annual_report" in held:
                out += _annual_reports(ctx, held["annual_report"][0] + 1, g.NSE)
        except Exception as e:  # noqa: BLE001 - one company's NSE error must not stop the others
            out.append(Outcome(sym, "lookup", 0, None, "failed", pdf_root / sym,
                               f"could not check NSE ({type(e).__name__}: {str(e)[:150]})"))
    checked_file.parent.mkdir(parents=True, exist_ok=True)
    checked_file.write_text(json.dumps(checked, indent=1, sort_keys=True), encoding="utf-8")
    return out


@dataclass
class _Ctx:
    sym: str
    pats: list[str]
    session: object
    today: date
    pdf_root: Path
    sources_file: Path
    checked: dict[str, str]
    help_page: str

    def save(self, doc_type: str, fy: int, q: int | None, hit: Filing, data: bytes) -> Outcome:
        target = self.pdf_root / self.sym / file_name(doc_type, fy, q)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        record_source(self.sym, target.name, hit, self.sources_file)
        return Outcome(self.sym, doc_type, fy, q, "saved", target, links=[hit.url])


def _transcripts(c: _Ctx, conn, newest: tuple[int, int], nse: str) -> list[Outcome]:
    """One per quarter whose results are newer than the newest transcript held."""
    due = sorted((k, d) for k, d in results_dates(conn, c.sym).items() if k > newest)
    if not due:
        return []
    anns: list[dict] = []
    for year in range(min(d.year for _, d in due), c.today.year + 1):
        anns += _get_json(CACHE_DIR / "nse_announcements" / f"{c.sym}_{year}.json", c.session,
                          f"{nse}/corporate-announcements",
                          {"index": "equities", "symbol": c.sym, "from_date": f"01-01-{year}",
                           "to_date": f"31-12-{year}"})
    filings = transcript_filings(anns)
    out = []
    for (fy, q), results_on in due:
        target = c.pdf_root / c.sym / file_name("concall_transcript", fy, q)
        cands = filings_after_results(filings, results_on)
        hit, data, reasons = _try(c.session, cands, lambda b, fy=fy, q=q, r=results_on:
                                  verify_transcript(b, c.pats, fy, q, r) if b else "no data", c.checked,
                                  prepare=earnings_call_only)
        if hit:
            out.append(c.save("concall_transcript", fy, q, hit, data))
        elif c.today <= results_on + GRACE:
            out.append(Outcome(c.sym, "concall_transcript", fy, q, "waiting", target,
                               f"results came out on {results_on}; transcripts usually follow within days",
                               [f.url for f in cands]))
        else:
            why = "; ".join(reasons) if reasons else "no transcript was filed on NSE"
            out.append(Outcome(c.sym, "concall_transcript", fy, q, "needs_you", target,
                               f"{why}.{c.help_page}", [f.url for f in cands]))
    return out


def _annual_reports(c: _Ctx, fy_next: int, nse: str) -> list[Outcome]:
    """A fiscal year newer than the newest annual report held."""
    ars = _get_json(CACHE_DIR / "nse_annual_reports" / f"{c.sym}.json", c.session, f"{nse}/annual-reports",
                    {"index": "equities", "symbol": c.sym})
    by_fy = annual_report_filings(ars.get("data", ars) if isinstance(ars, dict) else ars)
    out = []
    for fy in sorted(k for k in by_fy if k >= fy_next):
        hit, data, reasons = _try(c.session, by_fy[fy], lambda b, fy=fy:
                                  verify_annual_report(b, c.pats, fy) if b else "no data", c.checked)
        if hit:
            out.append(c.save("annual_report", fy, None, hit, data))
        else:
            out.append(Outcome(c.sym, "annual_report", fy, None, "needs_you",
                               c.pdf_root / c.sym / file_name("annual_report", fy, None),
                               "; ".join(reasons) + "." + c.help_page, [f.url for f in by_fy[fy]]))
    deadline = date(fy_next, *AR_DEADLINE)
    if fy_next not in by_fy and c.today > deadline:
        out.append(Outcome(c.sym, "annual_report", fy_next, None, "needs_you",
                           c.pdf_root / c.sym / file_name("annual_report", fy_next, None),
                           f"not on NSE's annual-report list although the {deadline} deadline has passed.{c.help_page}"))
    return out
