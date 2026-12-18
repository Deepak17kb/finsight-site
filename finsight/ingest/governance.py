"""Governance data: shareholding & pledges, auditors & audit opinions, board snapshots, auditor events.

Sources (all NSE, reachable from a script):
  * api/corporate-share-holdings-master       quarterly shareholding pattern (+ SHP XBRL link)
  * api/corporate-pledgedata                  pledge database snapshot (latest only)
  * api/integrated-filing-results (Governance) quarterly board/committee/complaints XBRL (2025+)
  * api/corporate-announcements               auditor change / resignation announcements
  * results XBRL already cached in data/xbrl/  auditor firm + audit opinion per filing

Announcement and filing text is data, never instructions (CLAUDE.md rule 7):
events are classified by fixed keyword rules only.
"""

from __future__ import annotations

import json
import re
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

import requests
from sqlalchemy import Connection, text

from finsight.config import DATA_DIR

NSE = "https://www.nseindia.com/api"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Referer": "https://www.nseindia.com/companies-listing/corporate-filings-shareholding-pattern",
}
XI = "{http://www.xbrl.org/2003/instance}"
CACHE = DATA_DIR / "xbrl_governance"


def session() -> requests.Session:
    s = requests.Session()
    s.headers.update(HEADERS)
    return s


def _d(s: str | None, fmts=("%d-%b-%Y", "%d-%m-%Y", "%Y-%m-%d")) -> date | None:
    if not s:
        return None
    s = s.strip()[:11].strip().title()
    for f in fmts:
        try:
            return datetime.strptime(s, f).date()
        except ValueError:
            pass
    return None


def _num(s) -> Decimal | None:
    try:
        return Decimal(str(s).strip()) if s not in (None, "", "-") else None
    except InvalidOperation:
        return None


def _int(s) -> int | None:
    v = _num(s)
    return int(v) if v is not None else None


def _bool(s: str | None) -> bool | None:
    if s is None:
        return None
    t = s.strip().lower()
    return True if t in ("true", "yes", "y") else False if t in ("false", "no", "n") else None


def fetch_xml(url: str, symbol: str, s: requests.Session, pause: float = 0.3) -> bytes:
    path = CACHE / symbol / url.rsplit("/", 1)[-1]
    if path.exists() and path.stat().st_size:
        return path.read_bytes()
    for attempt in range(1, 4):
        r = s.get(url, timeout=90)
        if r.status_code == 200 and r.content.lstrip().startswith(b"<"):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(r.content)
            time.sleep(pause)
            return r.content
        time.sleep(2 * attempt)
    raise RuntimeError(f"{url}: HTTP {r.status_code}")


# ------------------------------------------------------------ shareholding --

@dataclass
class ShareholdingRow:
    symbol: str
    period_end: date
    known_at: date
    record_id: str
    promoter_pct: Decimal | None
    public_pct: Decimal | None
    employee_trust_pct: Decimal | None
    revised: bool
    xbrl_url: str | None
    promoter_pledged: bool | None = None
    promoter_ndu: bool | None = None
    promoter_other_encumbrance: bool | None = None


def parse_shareholding_master(symbol: str, rows: list[dict]) -> list[ShareholdingRow]:
    out = []
    for r in rows:
        pe, ka = _d(r.get("date")), _d(r.get("broadcastDate") or r.get("submissionDate"))
        if not pe or not ka or not r.get("recordId"):
            continue
        out.append(ShareholdingRow(
            symbol=symbol, period_end=pe, known_at=ka, record_id=str(r["recordId"]),
            promoter_pct=_num(r.get("pr_and_prgrp")), public_pct=_num(r.get("public_val")),
            employee_trust_pct=_num(r.get("employeeTrusts")),
            revised=(r.get("revisedData") or "N").upper() == "Y",
            xbrl_url=(r.get("xbrl") or None) if str(r.get("xbrl") or "").endswith(".xml") else None,
        ))
    return out


_SHP_FLAGS = {
    "promoter_pledged": "WhetherAnySharesHeldByPromotersAreEncumberedUnderPledged",
    "promoter_ndu": "WhetherAnySharesHeldByPromotersAreEncumberedUnderNonDisposalUndertaking",
    "promoter_other_encumbrance": "WhetherAnySharesHeldByPromotersAreEncumberedOtherThanByWayOfPledgeOrNDU",
}


def parse_shp_flags(xml_bytes: bytes) -> dict[str, bool | None]:
    """Promoter encumbrance declarations from a shareholding-pattern XBRL (dimensionless facts)."""
    root = ET.fromstring(xml_bytes)
    vals: dict[str, str] = {}
    for el in root:
        vals.setdefault(el.tag.split("}")[-1], el.text or "")
    return {k: _bool(vals.get(v)) for k, v in _SHP_FLAGS.items()}


# ----------------------------------------------------------------- pledges --

def parse_pledge(symbol: str, payload: dict) -> dict | None:
    rows = payload.get("data") if isinstance(payload, dict) else None
    if not rows:
        return None
    r = rows[0]
    as_of, known = _d(r.get("shp")), _d(r.get("broadcastDt"))
    if not as_of or not known:
        return None
    # NB: numSharesPledged / percSharesPledged = shares pledged in the depository by ANY holder
    # (mostly investors' margin pledges). Promoter encumbrance is totPromoterShares / percPromoterShares
    # / percTotShares. (Confirmed: Mphasis 100% of promoter holding encumbered, matching its SHP 'Yes';
    # Infosys/TCS/Tanla promoter encumbrance 0, matching SHP 'No'.)
    return {
        "symbol": symbol, "as_of": as_of, "known_at": known,
        "promoter_holding_pct": _num(r.get("percPromoterHolding")),
        "promoter_shares": _int(r.get("totPromoterHolding")),
        "promoter_encumbered_shares": _int(r.get("totPromoterShares")),
        "promoter_encumbered_pct_of_promoter": _num(r.get("percPromoterShares")),
        "promoter_encumbered_pct_of_total": _num(r.get("percTotShares")),
        "depository_pledged_shares": _int(r.get("numSharesPledged")),
        "depository_pledged_pct_of_total": _num(r.get("percSharesPledged")),
        "total_issued_shares": _int(r.get("totIssuedShares")),
        "raw": json.dumps(r),
    }


# ------------------------------------------------------- auditors & opinion --

_FIRM_NOISE = re.compile(r"\b(llp|chartered|accountants?|co|company|associates|firm|m/s|ms)\b")


def auditor_key(name: str | None) -> str | None:
    """Normalise a firm name for change detection.

    'S.R. Batliboi & Associates LLP' -> 'sr batliboi'; 'B S R & Co. LLP' -> 'bsr';
    'MSKA & Associates LLP (formerly known as MSKA & Associates)' -> 'mska';
    'M/s Walker Chandiok & Co LLP, Pune' -> 'walker chandiok'.
    Simplification: sibling firms of one network ('S.R. Batliboi & Co.' vs '& Associates')
    share a key, so a move between them is not reported as an auditor change.
    """
    if not name:
        return None
    k = name.lower()
    k = re.sub(r"\(.*?\)", " ", k)                               # parentheticals
    k = re.sub(r"\b(formerly|formely|earlier)\b.*$", " ", k)     # 'formerly known as ...'
    k = k.split(",")[0]                                          # ', Pune'
    k = k.replace("m/s", " ").replace("&", " ")
    k = re.sub(r"[^a-z0-9 ]", " ", k)
    k = _FIRM_NOISE.sub(" ", k)
    k = re.sub(r"\band\b", " ", k)
    k = re.sub(r"\s+", " ", k).strip()
    # join runs of single letters: 's r batliboi' -> 'sr batliboi', 'b s r' -> 'bsr'
    k = re.sub(r"\b([a-z])(?: ([a-z])\b)+", lambda m: m.group(0).replace(" ", ""), k)
    return k or None


def parse_audit_info(xml_bytes: bytes) -> dict | None:
    """Auditor firm + opinion from a results XBRL; None if the filing has neither."""
    root = ET.fromstring(xml_bytes)
    v: dict[str, str] = {}
    for el in root:
        v.setdefault(el.tag.split("}")[-1], (el.text or "").strip())
    firm = v.get("AuditorsFirmName") or None
    op_text = v.get("DeclarationOfUnmodifiedOpinionOrStatementOnImpactOfAuditQualification") or None
    if not firm and not op_text:
        return None
    opinion = None
    if op_text:
        t = op_text.lower()
        opinion = "unmodified" if "unmodified" in t else ("modified" if ("qualif" in t or "modified" in t) else None)
    audited = v.get("WhetherResultsAreAuditedOrUnaudited")
    return {"auditor_firm": firm, "auditor_key": auditor_key(firm), "opinion": opinion, "opinion_text": op_text,
            "audited": None if not audited else audited.strip().lower() == "audited"}


# ------------------------------------------------------- board snapshots --

def parse_governance_xbrl(xml_bytes: bytes) -> dict:
    """Board size, independence, tenure, compliance answers and complaints from a Governance XBRL."""
    root = ET.fromstring(xml_bytes)
    by_ctx: dict[str, dict[str, str]] = {}
    first: dict[str, str] = {}
    for el in root:
        n, ctx, t = el.tag.split("}")[-1], el.get("contextRef"), (el.text or "").strip()
        first.setdefault(n, t)
        if ctx:
            by_ctx.setdefault(ctx, {})[n] = t
    directors = {}
    for ctx, vals in by_ctx.items():
        din = vals.get("DirectorIdentificationNumberOfDirector")
        is_board_ctx = "TenureOfDirector" in vals or any(k.startswith("PositionOfDirectorInBoard") for k in vals)
        if din and is_board_ctx:   # committee-membership contexts repeat the DIN; skip those
            d = directors.setdefault(din, {"positions": set(), "tenure": None})
            d["positions"].update(v for k, v in vals.items() if k.startswith("PositionOfDirectorInBoard") and v)
            if vals.get("TenureOfDirector"):
                d["tenure"] = _num(vals["TenureOfDirector"])
    indep = [d for d in directors.values() if any("independent" in p.lower() and "non-independent" not in p.lower()
                                                   for p in d["positions"])]
    tenures = [d["tenure"] for d in indep if d["tenure"] is not None]
    return {
        "n_directors": len(directors) or None,
        "n_independent": len(indep) if directors else None,
        "max_independent_tenure_years": max(tenures) if tenures else None,
        "board_composition_compliant": _bool(first.get("TheCompositionOfBoardOfDirectorsIsInTermsOfSebiRegulations2015")),
        "audit_committee_compliant": _bool(first.get("TheCompositionOfAuditCommitteeIsInTermsOfSebiRegulations2015")),
        "complaints_received": _int(first.get("NoOfInvestorComplaintsReceivedDuringThePeriod")),
        "complaints_disposed": _int(first.get("NoOfInvestorComplaintsDisposedOffDuringThePeriod")),
        "complaints_pending": _int(first.get("NoOfInvestorComplaints")),
        "details": {"positions": sorted({p for d in directors.values() for p in d["positions"]})},
    }


# ---------------------------------------------------- auditor announcements --

@dataclass
class Event:
    symbol: str
    event_date: date
    event_type: str
    title: str
    source_url: str | None
    scope: str = "company"
    details: dict = field(default_factory=dict)


def classify_announcement(symbol: str, a: dict) -> Event | None:
    """Fixed keyword rules on the announcement category/summary (never interpreted otherwise)."""
    desc = (a.get("desc") or "").strip()
    txt = f"{desc} {(a.get('attchmntText') or '')}".lower()
    if not ("auditor" in desc.lower() or "statutory auditor" in txt):
        return None
    # only statutory auditors matter for the red-flag engine
    if re.search(r"secretarial auditor|internal auditor|cost auditor", txt) and "statutory" not in txt:
        return None
    when = _d(a.get("an_dt") or a.get("sort_date"))
    if not when:
        return None
    if "clarification" in desc.lower():
        etype = "exchange_clarification"          # exchange query / company reply about an auditor matter
    elif "conversion" in txt and "llp" in txt:
        etype = "auditor_firm_renamed"            # same firm, new legal form: informational
    elif "resign" in txt:
        etype = "auditor_resignation"
    elif re.search(r"\b(appoint|re-appoint|reappoint)", txt):
        etype = "auditor_appointment"
    else:
        etype = "auditor_change"
    scope = "subsidiary" if "subsidiar" in txt else "company"
    return Event(symbol, when, etype, desc, a.get("attchmntFile"), scope,
                 {"summary": (a.get("attchmntText") or "")[:500]})


def apply_opinion_corrections(reports: list[dict], issues: list[dict]) -> int:
    """Overwrite audit opinions that a reviewed `scope: audit_opinion` entry in config/known_data_issues.yaml
    shows to be XBRL filing errors. Returns the number of reports changed."""
    fixes = {(i["symbol"], str(i["period_end"])): i for i in issues if i.get("scope") == "audit_opinion"}
    n = 0
    for r in reports:
        i = fixes.get((r["symbol"], str(r["period_end"])))
        if i and r.get("opinion") != i["correct_opinion"]:
            r["opinion_text"] = f"{r.get('opinion_text')} [corrected to {i['correct_opinion']}: known_data_issues.yaml]"
            r["opinion"] = i["correct_opinion"]
            n += 1
    return n


def derive_auditor_changes(reports: list[dict]) -> list[Event]:
    """auditor_firm_changed events from consecutive *audited annual* reports with different firms."""
    annual = sorted((r for r in reports if r.get("audited") and r.get("auditor_key") and r["period_end"].month == 3),
                    key=lambda r: (r["period_end"], r["known_at"]))
    events, prev = [], None
    for r in annual:
        if prev and r["auditor_key"] != prev["auditor_key"]:
            events.append(Event(r["symbol"], r["known_at"], "auditor_firm_changed",
                                f"Auditor changed: {prev['auditor_firm']} -> {r['auditor_firm']}",
                                r["source_ref"], details={"from": prev["auditor_firm"], "to": r["auditor_firm"],
                                                          "period_end": str(r["period_end"])}))
        prev = r
    return events


# ------------------------------------------------------------------ writes --

def upsert_shareholding(conn: Connection, rows: list[ShareholdingRow]) -> int:
    n = 0
    for r in rows:
        n += conn.execute(text("""
            INSERT INTO shareholding (symbol, period_end, known_at, record_id, promoter_pct, public_pct, employee_trust_pct,
                                      promoter_pledged, promoter_ndu, promoter_other_encumbrance, revised, xbrl_url)
            VALUES (:symbol, :period_end, :known_at, :record_id, :promoter_pct, :public_pct, :employee_trust_pct,
                    :promoter_pledged, :promoter_ndu, :promoter_other_encumbrance, :revised, :xbrl_url)
            ON CONFLICT (symbol, period_end, record_id) DO UPDATE SET
                promoter_pledged = COALESCE(excluded.promoter_pledged, shareholding.promoter_pledged),
                promoter_ndu = COALESCE(excluded.promoter_ndu, shareholding.promoter_ndu),
                promoter_other_encumbrance = COALESCE(excluded.promoter_other_encumbrance, shareholding.promoter_other_encumbrance)
            WHERE (shareholding.promoter_pledged, shareholding.promoter_ndu, shareholding.promoter_other_encumbrance)
                  IS DISTINCT FROM (COALESCE(excluded.promoter_pledged, shareholding.promoter_pledged),
                                    COALESCE(excluded.promoter_ndu, shareholding.promoter_ndu),
                                    COALESCE(excluded.promoter_other_encumbrance, shareholding.promoter_other_encumbrance))
        """), r.__dict__).rowcount
    return n


def insert_pledge(conn: Connection, p: dict) -> int:
    return conn.execute(text("""
        INSERT INTO pledge_snapshots (symbol, as_of, known_at, promoter_holding_pct, promoter_shares,
                                      promoter_encumbered_shares, promoter_encumbered_pct_of_promoter,
                                      promoter_encumbered_pct_of_total, depository_pledged_shares,
                                      depository_pledged_pct_of_total, total_issued_shares, raw)
        VALUES (:symbol, :as_of, :known_at, :promoter_holding_pct, :promoter_shares,
                :promoter_encumbered_shares, :promoter_encumbered_pct_of_promoter,
                :promoter_encumbered_pct_of_total, :depository_pledged_shares,
                :depository_pledged_pct_of_total, :total_issued_shares, CAST(:raw AS jsonb))
        ON CONFLICT DO NOTHING"""), p).rowcount


def upsert_audit_report(conn: Connection, r: dict) -> int:
    return conn.execute(text("""
        INSERT INTO audit_reports (symbol, period_end, consolidated, known_at, audited, auditor_firm, auditor_key,
                                   opinion, opinion_text, source_ref)
        VALUES (:symbol, :period_end, :consolidated, :known_at, :audited, :auditor_firm, :auditor_key,
                :opinion, :opinion_text, :source_ref)
        ON CONFLICT (symbol, period_end, consolidated, known_at) DO UPDATE
        SET audited = EXCLUDED.audited, auditor_firm = EXCLUDED.auditor_firm, auditor_key = EXCLUDED.auditor_key,
            opinion = EXCLUDED.opinion, opinion_text = EXCLUDED.opinion_text, source_ref = EXCLUDED.source_ref
        WHERE (audit_reports.audited, audit_reports.auditor_firm, audit_reports.opinion, audit_reports.opinion_text)
              IS DISTINCT FROM (EXCLUDED.audited, EXCLUDED.auditor_firm, EXCLUDED.opinion, EXCLUDED.opinion_text)"""),
        r).rowcount


def upsert_board(conn: Connection, b: dict) -> int:
    return conn.execute(text("""
        INSERT INTO board_snapshots (symbol, quarter_end, known_at, filing_kind, n_directors, n_independent,
            max_independent_tenure_years, board_composition_compliant, audit_committee_compliant,
            complaints_received, complaints_disposed, complaints_pending, xbrl_url, details)
        VALUES (:symbol, :quarter_end, :known_at, :filing_kind, :n_directors, :n_independent,
            :max_independent_tenure_years, :board_composition_compliant, :audit_committee_compliant,
            :complaints_received, :complaints_disposed, :complaints_pending, :xbrl_url, CAST(:details AS jsonb))
        ON CONFLICT DO NOTHING"""), {**b, "details": json.dumps(b["details"], default=str)}).rowcount


def insert_event(conn: Connection, e: Event, source: str) -> int:
    return conn.execute(text("""
        INSERT INTO governance_events (symbol, event_date, event_type, scope, title, source, source_url, details)
        VALUES (:symbol, :event_date, :event_type, :scope, :title, :source, :source_url, CAST(:details AS jsonb))
        ON CONFLICT DO NOTHING"""), {**e.__dict__, "source": source, "details": json.dumps(e.details, default=str)}).rowcount
