"""XBRL vs PDF cross-check -> data_quality_flags (flag_type='xbrl_pdf_mismatch').

Every PDF fact version is compared with the XBRL version that was *known on the
same date* (bitemporal as-of), so a later restatement in an annual report is
reported as such, not as a parsing error.

If the two values differ by an exact power of ten (a units slip in one filing),
the flag records ``prefer='pdf'`` and ``finsight.facts.facts_frame`` will read
the PDF value for that one fact. Otherwise both values are kept and the flag
stays open for review; nothing is overwritten.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path

import yaml
from sqlalchemy import Connection, text

from finsight.config import CONFIG_DIR

FLAG = "xbrl_pdf_mismatch"

_PAIRS = text("""
SELECT p.symbol, p.metric, p.period_type, p.fiscal_year, p.fiscal_quarter, p.consolidated,
       p.value AS pdf_value, p.known_at AS pdf_known_at, p.source_ref AS pdf_ref,
       x.value AS xbrl_value, x.known_at AS xbrl_known_at, x.source_ref AS xbrl_ref
FROM financial_facts p
JOIN financial_facts x
  ON x.source = 'xbrl' AND x.symbol = p.symbol AND x.metric = p.metric AND x.period_type = p.period_type
 AND x.fiscal_year = p.fiscal_year AND COALESCE(x.fiscal_quarter, 0) = COALESCE(p.fiscal_quarter, 0)
 AND x.consolidated = p.consolidated
 AND x.known_at <= p.known_at AND (x.superseded_at IS NULL OR x.superseded_at > p.known_at)
WHERE p.source = 'pdf'
""")


@dataclass
class CrossCheckResult:
    compared: int
    matched: int
    mismatches: list[dict]


def tolerance(metric: str, value: float) -> float:
    if metric.startswith("eps"):
        return 0.011                       # EPS printed to 2 decimals
    return max(abs(value) * 0.0005, 1e7)   # 0.05% or Rs 1 crore (rounding in crore-presented reports)


def power_of_ten_ratio(a: float, b: float) -> int | None:
    """k if a/b is 10**k within 1% (k != 0), else None."""
    if a == 0 or b == 0 or (a > 0) != (b > 0):
        return None
    k = round(math.log10(abs(a / b)))
    if k != 0 and abs(abs(a / b) / 10**k - 1) < 0.01:
        return k
    return None


def load_known_issues(path: Path = CONFIG_DIR / "known_data_issues.yaml") -> list[dict]:
    if not path.exists():
        return []
    issues = yaml.safe_load(path.read_text(encoding="utf-8")).get("issues", [])
    for i in issues:
        i["metric"] = [i["metric"]] if isinstance(i["metric"], str) else i["metric"]
    return issues


def _known(issues: list[dict], symbol: str, metric: str, fy: int) -> dict | None:
    for i in issues:
        if i.get("scope") == "xbrl_suspect":
            continue
        if i["symbol"] == symbol and metric in i["metric"] and (not i.get("fiscal_years") or fy in i["fiscal_years"]):
            return i
    return None


SUSPECT = "xbrl_suspect"


def sync_suspect_flags(conn: Connection, issues: list[dict] | None = None) -> int:
    """Write one 'xbrl_suspect' flag per XBRL fact key covered by a reviewed
    `scope: xbrl_suspect` entry; facts_frame drops those XBRL values."""
    issues = load_known_issues() if issues is None else issues
    conn.execute(text("DELETE FROM data_quality_flags WHERE flag_type = :t"), {"t": SUSPECT})
    n = 0
    for i in (x for x in issues if x.get("scope") == SUSPECT):
        rows = conn.execute(text(
            "SELECT symbol, metric, period_type, fiscal_year, fiscal_quarter, value, source_ref FROM financial_facts"
            " WHERE source = 'xbrl' AND superseded_at IS NULL AND symbol = :s AND metric = ANY(:m)"
            " AND period_type = :pt AND fiscal_year = ANY(:fy) AND COALESCE(fiscal_quarter, 0) = ANY(:fq)"),
            {"s": i["symbol"], "m": i["metric"], "pt": i.get("period_type", "quarter"),
             "fy": i["fiscal_years"], "fq": i.get("fiscal_quarters") or [0]}).mappings().all()
        for r in rows:
            conn.execute(text(
                "INSERT INTO data_quality_flags (symbol, metric, period_type, fiscal_year, fiscal_quarter, flag_type,"
                " value_a, source_a, ref_a, details, resolved) VALUES (:symbol, :metric, :period_type, :fiscal_year,"
                " :fiscal_quarter, :t, :value, 'xbrl', :source_ref, CAST(:d AS jsonb), :resolved)"),
                {**r, "t": SUSPECT, "resolved": bool(i.get("resolved", True)), "d": json.dumps({"prefer": i.get("prefer", "exclude"), "note": " ".join(i["note"].split())})})
            n += 1
    return n


def run_crosscheck(conn: Connection) -> CrossCheckResult:
    rows = conn.execute(_PAIRS).mappings().all()
    issues = load_known_issues()
    mismatches = []
    for r in rows:
        x, p = float(r["xbrl_value"]), float(r["pdf_value"])
        if abs(x - p) <= tolerance(r["metric"], x):
            continue
        k = power_of_ten_ratio(x, p)
        # A PDF value whose unit was inferred could itself be off by a power of ten,
        # so it must never be auto-preferred on that pattern.
        if k is not None and "unit=inferred" in (r["pdf_ref"] or ""):
            k = None
        known = _known(issues, r["symbol"], r["metric"], int(r["fiscal_year"]))
        mismatches.append({
            **{k_: r[k_] for k_ in ("symbol", "metric", "period_type", "fiscal_year", "fiscal_quarter", "consolidated")},
            "xbrl": x, "pdf": p, "xbrl_ref": r["xbrl_ref"], "pdf_ref": r["pdf_ref"],
            "details": {
                "abs_diff": x - p,
                "pct_diff": (x - p) / p * 100 if p else None,
                "scale_error_power_of_ten": k,
                "prefer": "pdf" if k is not None else None,
                "pdf_known_at": str(r["pdf_known_at"]), "xbrl_known_at": str(r["xbrl_known_at"]),
                "note": ("XBRL value is 10^%d x the PDF value: units slip in the XBRL filing" % k) if k is not None
                        else "values differ beyond rounding; review (restatement, reclassification or extraction)",
            },
        })
        if known:  # reviewed explanation from config/known_data_issues.yaml
            d = mismatches[-1]["details"]
            d["note"] = " ".join(known["note"].split())
            d["reviewed"] = True
            d["prefer"] = known.get("prefer", d["prefer"])
            d["resolved"] = bool(known.get("resolved"))
    conn.execute(text("DELETE FROM data_quality_flags WHERE flag_type = :t"), {"t": FLAG})
    for m in mismatches:
        conn.execute(text(
            "INSERT INTO data_quality_flags (symbol, metric, period_type, fiscal_year, fiscal_quarter, flag_type,"
            " value_a, source_a, ref_a, value_b, source_b, ref_b, details, resolved)"
            " VALUES (:symbol, :metric, :period_type, :fiscal_year, :fiscal_quarter, :t, :xbrl, 'xbrl', :xbrl_ref,"
            " :pdf, 'pdf', :pdf_ref, CAST(:details AS jsonb), :resolved)"),
            {**m, "t": FLAG, "details": json.dumps(m["details"], default=str),
             "resolved": m["details"].get("resolved", m["details"]["prefer"] is not None)})
    sync_suspect_flags(conn, issues)
    return CrossCheckResult(compared=len(rows), matched=len(rows) - len(mismatches), mismatches=mismatches)
