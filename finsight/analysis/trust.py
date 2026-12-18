"""Data trust report: how FinSight checks its own figures, and what the checks found.

Read-only. It summarises what the Phase 1 loaders and checks already stored:
  * fact versions by source (exchange XBRL, annual-report PDFs) and how many were later restated;
  * the XBRL-vs-PDF cross-check (pairs compared and matched now; the pairing query is the cross-check's own);
  * every reviewed data issue in config/known_data_issues.yaml, sorted into
      filing_error     an error in the company's own filing (readers use the PDF value or leave the period out),
      our_extraction   an error in FinSight's own PDF reading that the cross-check caught,
      classification / regrouping / restatement   both values are right; they are presented differently;
  * restatements: the value first known, the value that replaced it, and when (the bitemporal history);
  * price-series anomalies.

Nothing here re-runs a check or edits a value: run_crosscheck() writes flags, so it is not called.
"""

from __future__ import annotations

import re
from collections import Counter

from sqlalchemy import Connection, text

from finsight.crosscheck import _PAIRS, load_known_issues, tolerance

CRORE = 1e7
KINDS = {
    "filing_error": "Error in the company's own filing",
    "our_extraction": "Error in FinSight's own PDF reading, caught by the cross-check",
    "classification": "Classification difference (both values correct)",
    "regrouping": "Prior periods regrouped by the company",
    "restatement": "Restatement by the company",
    "explained": "Explained difference",
}
_PDF_REF = re.compile(r"(data/pdfs/[^\s,;)#]+\.pdf)(?:#page=(\d+))?")


def _note(issue: dict) -> str:
    return " ".join(str(issue.get("note", "")).split())


def issue_kind(issue: dict) -> str:
    note = _note(issue).lower()
    prefer = issue.get("prefer")
    if prefer == "xbrl":                     # the PDF reading was wrong, so the filing's XBRL is kept
        return "our_extraction"
    if prefer in ("pdf", "exclude") or note.startswith("xbrl filing error") or issue.get("scope") == "audit_opinion":
        return "filing_error"
    first = note.split(".", 1)[0].strip()
    return first if first in ("classification", "regrouping", "restatement") else "explained"


def found_by(issue: dict) -> str:
    note = _note(issue).lower()
    if "anomaly detector" in note:
        return "anomaly detector (Phase 3)"
    if issue.get("scope") == "xbrl_suspect":
        return "quarters-add-up-to-the-year check"
    if issue.get("scope") == "audit_opinion":
        return "governance review against the results PDF"
    return "XBRL vs annual-report cross-check"


def _period(issue: dict) -> str:
    years = issue.get("fiscal_years") or []
    quarters = issue.get("fiscal_quarters") or []
    if issue.get("period_end"):
        return f"year ended {issue['period_end']}"
    if not years:
        return "all years"
    if quarters:
        return ", ".join(f"Q{q} FY{y}" for y in years for q in quarters)
    return ", ".join(f"FY{y}" for y in years)


def _metrics(issue: dict) -> list[str]:
    m = issue.get("metric")
    return [m] if isinstance(m, str) else list(m or [])


def citation_from_ref(ref: str | None) -> str | None:
    """'data/pdfs/X/a.pdf#page=8&sha256=..' or a note's 'data/pdfs/X/a.pdf, p.1' -> 'data/pdfs/X/a.pdf#page=8'."""
    m = _PDF_REF.search(ref or "")
    if not m:
        return None
    page = m.group(2)
    if page is None:
        p = re.search(r"\bp\.\s?(\d+)", (ref or "")[m.end():m.end() + 12])
        page = p.group(1) if p else None
    return m.group(1) + (f"#page={page}" if page else "")


def _examples(flags: list[dict], issue: dict, limit: int = 3) -> list[dict]:
    """Flagged value pairs this issue explains (XBRL value vs the other source), largest gap first."""
    metrics, years = set(_metrics(issue)), set(issue.get("fiscal_years") or [])
    quarters = set(issue.get("fiscal_quarters") or [])
    out = []
    for f in flags:
        if f["symbol"] != issue["symbol"] or (metrics and f["metric"] not in metrics):
            continue
        if years and f["fiscal_year"] not in years:
            continue
        if quarters and f["fiscal_quarter"] not in quarters:
            continue
        if f["value_a"] is None:
            continue
        a, b = float(f["value_a"]), None if f["value_b"] is None else float(f["value_b"])
        out.append({"metric": f["metric"],
                    "period": (f"Q{f['fiscal_quarter']} " if f["fiscal_quarter"] else "") + f"FY{f['fiscal_year']}",
                    "xbrl": a, "other": b, "other_source": f["source_b"],
                    "citation": citation_from_ref(f["ref_b"]),
                    "gap_pct": None if not b else round((a - b) / abs(b) * 100, 2)})
    out.sort(key=lambda e: -abs(e["gap_pct"] or 0))
    return out[:limit]


def crosscheck_counts(conn: Connection) -> dict:
    rows = conn.execute(_PAIRS).mappings().all()
    matched = sum(abs(float(r["xbrl_value"]) - float(r["pdf_value"])) <= tolerance(r["metric"], float(r["xbrl_value"]))
                  for r in rows)
    return {"compared": len(rows), "matched": matched, "mismatched": len(rows) - matched,
            "companies": len({r["symbol"] for r in rows})}


def restatements(conn: Connection) -> list[dict]:
    rows = conn.execute(text("""
        SELECT o.symbol, o.metric, o.period_type, o.fiscal_year, o.fiscal_quarter, o.source,
               o.value AS old_value, o.known_at AS old_known, n.value AS new_value, n.known_at AS new_known,
               n.source_ref AS new_ref
        FROM financial_facts o
        JOIN financial_facts n
          ON n.symbol = o.symbol AND n.metric = o.metric AND n.period_type = o.period_type
         AND n.fiscal_year = o.fiscal_year AND COALESCE(n.fiscal_quarter, 0) = COALESCE(o.fiscal_quarter, 0)
         AND n.consolidated = o.consolidated AND n.source = o.source AND n.known_at = o.superseded_at
        WHERE o.superseded_at IS NOT NULL
        ORDER BY o.symbol, o.fiscal_year, o.fiscal_quarter NULLS FIRST, o.metric""")).mappings().all()
    out = []
    for r in rows:
        old, new = float(r["old_value"]), float(r["new_value"])
        out.append({"symbol": r["symbol"], "metric": r["metric"], "source": r["source"],
                    "period": (f"Q{r['fiscal_quarter']} " if r["fiscal_quarter"] else "") + f"FY{r['fiscal_year']}",
                    "first_value": old, "first_known": str(r["old_known"]),
                    "new_value": new, "new_known": str(r["new_known"]),
                    "change_pct": None if old == 0 else round((new - old) / abs(old) * 100, 2),
                    "citation": citation_from_ref(r["new_ref"])})
    return out


def trust_report(conn: Connection) -> dict:
    facts = {r[0]: r[1] for r in conn.execute(text("SELECT source, count(*) FROM financial_facts GROUP BY 1"))}
    n_companies = conn.execute(text("SELECT count(DISTINCT symbol) FROM financial_facts")).scalar()
    flag_rows = [dict(r) for r in conn.execute(text(
        "SELECT symbol, metric, period_type, fiscal_year, fiscal_quarter, flag_type, value_a, source_a, ref_a,"
        " value_b, source_b, ref_b, details, resolved FROM data_quality_flags")).mappings()]
    by_type = Counter(f["flag_type"] for f in flag_rows)
    open_by_type = Counter(f["flag_type"] for f in flag_rows if not f["resolved"])
    mismatch_flags = [f for f in flag_rows if f["flag_type"] in ("xbrl_pdf_mismatch", "xbrl_quarters_vs_annual")]

    issues = []
    for i in load_known_issues():
        kind = issue_kind(i)
        issues.append({"symbol": i["symbol"], "kind": kind, "kind_label": KINDS[kind], "period": _period(i),
                       "metrics": _metrics(i), "found_by": found_by(i), "action": _action(i, kind),
                       "note": _note(i), "citation": citation_from_ref(_note(i)),
                       "examples": [] if i.get("scope") else _examples(mismatch_flags, i),
                       "resolved": bool(i.get("resolved"))})
    order = list(KINDS)
    issues.sort(key=lambda x: (order.index(x["kind"]), x["symbol"]))
    prices = [{"symbol": f["symbol"], **{k: f["details"].get(k) for k in ("date", "kind", "detail", "exclude")}}
              for f in flag_rows if f["flag_type"] == "price_anomaly"]
    return {
        "facts": {"total": sum(facts.values()), "by_source": facts, "companies": n_companies},
        "crosscheck": crosscheck_counts(conn),
        "flags": {"by_type": dict(by_type), "open": sum(open_by_type.values()), "open_by_type": dict(open_by_type)},
        "issues": issues,
        "issue_counts": dict(Counter(i["kind"] for i in issues)),
        "restatements": restatements(conn),
        "price_anomalies": prices,
        "note": "Read-only summary of the stored checks. Values are never edited: a confirmed filing error is either "
                "replaced by the PDF value or left missing, and every case is explained in "
                "config/known_data_issues.yaml.",
    }


def _action(issue: dict, kind: str) -> str:
    prefer = issue.get("prefer")
    if prefer == "exclude":
        return "Whole filing left out; clean PDF figures used where they exist, the rest left missing (not rescaled)."
    if prefer == "pdf":
        return "Readers use the annual-report value."
    if prefer == "xbrl":
        return "Readers keep the XBRL value; the misread PDF value is ignored."
    if issue.get("scope") == "audit_opinion":
        return f"Audit opinion corrected to '{issue.get('correct_opinion', 'unmodified')}'."
    if kind in ("classification", "regrouping", "restatement"):
        return "Both values kept; readers never mix versions within a period."
    return "Explained; no change."
