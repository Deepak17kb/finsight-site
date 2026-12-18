"""Governance red-flag engine (Phase 4): transparent rules over the Phase 1 governance tables, point in time.

Every flag carries its evidence (date, source table, filing reference), so the Writer can cite it and the Verifier
can check it. Rules only, no ML: with 26 companies and no labelled governance failures, a trained model would
have nothing to learn from (stated in the README). Related-party transactions: AOC-2 arm's-length disclosures
for the 5 companies with annual reports (related_party.py); their size is in promoter_rpt.py (information, not a flag).

as_of(d): only rows public on or before d are used (known_at / event_date <= d), so a panel can be rebuilt
exactly as it would have looked on any past day.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta

from sqlalchemy import text
from sqlalchemy.engine import Connection

SEVERITY_POINTS = {"high": 3, "medium": 2, "low": 1}
LOOKBACK_YEARS = 3            # events older than this no longer raise a flag
STAKE_DROP_PP = (5.0, 10.0)   # promoter stake fall over 4 quarters: medium, high
ENCUMBRANCE_PCT = (10.0, 50.0)  # % of the promoter holding encumbered: low below the first, medium, high


@dataclass
class Evidence:
    date: date | None
    source: str
    ref: str | None
    detail: str


@dataclass
class RedFlag:
    symbol: str
    rule: str
    severity: str
    title: str
    evidence: list[Evidence] = field(default_factory=list)


def _rows(conn: Connection, sql: str, **params):
    return conn.execute(text(sql), params).mappings().all()


def auditor_exits(conn, symbol, d):
    out = []
    for r in _rows(conn, """SELECT event_date, scope, title, source_url, details->>'summary' AS summary
                            FROM governance_events WHERE symbol = :s AND event_type = 'auditor_resignation'
                            AND event_date <= :d AND event_date > :since ORDER BY event_date""",
                   s=symbol, d=d, since=d - timedelta(days=365 * LOOKBACK_YEARS)):
        sev = "high" if r["scope"] == "company" else "medium"
        who = "the company's statutory auditor" if r["scope"] == "company" else "the auditor of a material subsidiary"
        out.append(RedFlag(symbol, "auditor_resignation", sev, f"Resignation of {who} ({r['event_date']})",
                           [Evidence(r["event_date"], "governance_events (NSE announcement)", r["source_url"],
                                     r["summary"] or r["title"] or "")]))
    return out


def auditor_firm_change(conn, symbol, d):
    out = []
    for r in _rows(conn, """SELECT event_date, title, source_url FROM governance_events WHERE symbol = :s
                            AND event_type = 'auditor_firm_changed' AND event_date <= :d AND event_date > :since""",
                   s=symbol, d=d, since=d - timedelta(days=365 * LOOKBACK_YEARS)):
        out.append(RedFlag(symbol, "auditor_firm_changed", "low",
                           f"Audit firm changed ({r['event_date']}); may be mandatory rotation",
                           [Evidence(r["event_date"], "audit_reports (results XBRL)", r["source_url"], r["title"] or "")]))
    return out


def modified_opinion(conn, symbol, d):
    out = []
    for r in _rows(conn, """SELECT period_end, known_at, auditor_firm, source_ref, opinion_text FROM audit_reports
                            WHERE symbol = :s AND opinion = 'modified' AND known_at <= :d AND known_at > :since
                            ORDER BY period_end""", s=symbol, d=d, since=d - timedelta(days=365 * LOOKBACK_YEARS)):
        out.append(RedFlag(symbol, "modified_audit_opinion", "high",
                           f"Modified audit opinion for the period ended {r['period_end']}",
                           [Evidence(r["known_at"], "audit_reports (results XBRL)", r["source_ref"],
                                     f"{r['auditor_firm'] or 'auditor'}: {(r['opinion_text'] or '')[:200]}")]))
    return out


def promoter_encumbrance(conn, symbol, d):
    """Latest declaration on or before d: SHP flags, sized by the pledge database where available."""
    shp = _rows(conn, """SELECT quarter_end, known_at, xbrl_url, promoter_pledged, promoter_ndu,
                                promoter_other_encumbrance FROM (
                             SELECT period_end AS quarter_end, known_at, xbrl_url, promoter_pledged, promoter_ndu,
                                    promoter_other_encumbrance FROM shareholding
                             WHERE symbol = :s AND known_at <= :d ORDER BY period_end DESC, known_at DESC LIMIT 1) x""",
                s=symbol, d=d)
    pl = _rows(conn, """SELECT as_of, known_at, promoter_encumbered_pct_of_promoter AS pct FROM pledge_snapshots
                        WHERE symbol = :s AND known_at <= :d ORDER BY as_of DESC LIMIT 1""", s=symbol, d=d)
    if not shp or not any(shp[0][k] for k in ("promoter_pledged", "promoter_ndu", "promoter_other_encumbrance")):
        return []
    r = shp[0]
    kinds = [n for k, n in (("promoter_pledged", "pledge"), ("promoter_ndu", "non-disposal undertaking"),
                            ("promoter_other_encumbrance", "other encumbrance")) if r[k]]
    pct = float(pl[0]["pct"]) if pl and pl[0]["pct"] is not None else None
    sev = "medium" if pct is None else ("high" if pct >= ENCUMBRANCE_PCT[1] else
                                        "medium" if pct >= ENCUMBRANCE_PCT[0] else "low")
    ev = [Evidence(r["known_at"], "shareholding pattern (NSE XBRL)", r["xbrl_url"],
                   f"quarter ended {r['quarter_end']}: promoter {', '.join(kinds)} declared")]
    if pct is not None:
        ev.append(Evidence(pl[0]["known_at"], "pledge_snapshots (NSE pledge data)", None,
                           f"{pct:.2f}% of the promoter holding encumbered as of {pl[0]['as_of']}"))
    if pct == 0:
        title = "Promoter encumbrance declared in the shareholding pattern; the pledge database shows none"
    else:
        title = "Promoter shares encumbered" + (f" ({pct:.1f}% of the promoter stake)" if pct is not None else "")
    return [RedFlag(symbol, "promoter_encumbrance", sev, title, ev)]


def promoter_stake_drop(conn, symbol, d):
    rows = _rows(conn, """SELECT DISTINCT ON (period_end) period_end, known_at, promoter_pct, xbrl_url FROM shareholding
                          WHERE symbol = :s AND known_at <= :d AND promoter_pct IS NOT NULL
                          ORDER BY period_end DESC, known_at DESC LIMIT 5""", s=symbol, d=d)
    if len(rows) < 5:
        return []
    now, then = rows[0], rows[4]
    drop = float(then["promoter_pct"]) - float(now["promoter_pct"])
    if drop < STAKE_DROP_PP[0]:
        return []
    a, b = float(then["promoter_pct"]), float(now["promoter_pct"])
    if b == 0:      # a sponsor selling out or a reclassification to public: worth knowing, not a creeping sell-down
        sev, title = "medium", f"Promoter group exited or was reclassified as public ({a:.2f}% -> 0%)"
    else:
        sev = "high" if drop >= STAKE_DROP_PP[1] else "medium"
        title = f"Promoter stake fell {drop:.1f} pp in four quarters ({a:.2f}% -> {b:.2f}%)"
    return [RedFlag(symbol, "promoter_stake_drop", sev, title,
                    [Evidence(then["known_at"], "shareholding pattern (NSE XBRL)", then["xbrl_url"],
                              f"quarter ended {then['period_end']}: promoters {float(then['promoter_pct']):.2f}%"),
                     Evidence(now["known_at"], "shareholding pattern (NSE XBRL)", now["xbrl_url"],
                              f"quarter ended {now['period_end']}: promoters {float(now['promoter_pct']):.2f}%")])]


def exchange_queries(conn, symbol, d):
    rows = _rows(conn, """SELECT event_date, title, source_url FROM governance_events WHERE symbol = :s
                          AND event_type = 'exchange_clarification' AND event_date <= :d AND event_date > :since
                          ORDER BY event_date""", s=symbol, d=d, since=d - timedelta(days=365))
    if not rows:
        return []
    return [RedFlag(symbol, "exchange_clarification", "low",
                    f"{len(rows)} exchange clarification(s) in the last 12 months",
                    [Evidence(r["event_date"], "governance_events (NSE announcement)", r["source_url"], r["title"] or "")
                     for r in rows])]


def board_compliance(conn, symbol, d):
    rows = _rows(conn, """SELECT quarter_end, known_at, xbrl_url, board_composition_compliant AS board,
                                 audit_committee_compliant AS audit, max_independent_tenure_years AS tenure
                          FROM board_snapshots WHERE symbol = :s AND known_at <= :d
                          ORDER BY quarter_end DESC LIMIT 1""", s=symbol, d=d)
    if not rows:
        return []
    r, out = rows[0], []
    for col, what in (("board", "board composition"), ("audit", "audit committee composition")):
        if r[col] is False:
            out.append(RedFlag(symbol, f"{col}_noncompliant", "high",
                               f"Company declared its {what} non-compliant (quarter ended {r['quarter_end']})",
                               [Evidence(r["known_at"], "corporate governance report (NSE XBRL)", r["xbrl_url"], what)]))
    if r["tenure"] is not None and float(r["tenure"]) > 10:
        out.append(RedFlag(symbol, "independent_director_tenure", "medium",
                           f"An independent director has served {float(r['tenure']):.1f} years (limit: two 5-year terms)",
                           [Evidence(r["known_at"], "corporate governance report (NSE XBRL)", r["xbrl_url"], "tenure")]))
    return out


def filing_errors(conn, symbol, d):
    """Confirmed errors in the company's own XBRL filings (config/known_data_issues.yaml, Phase 1 checks)."""
    from finsight.fiscal import period_bounds

    rows = _rows(conn, """SELECT fiscal_year, fiscal_quarter, count(*) AS n FROM data_quality_flags
                          WHERE symbol = :s AND flag_type = 'xbrl_suspect' AND fiscal_year >= :fy
                          GROUP BY 1, 2 ORDER BY 1, 2""", s=symbol, fy=d.year - LOOKBACK_YEARS)
    # point in time: only filings for periods that had ended by d (the error was in public data from then on)
    rows = [r for r in rows if period_bounds(r["fiscal_year"], r["fiscal_quarter"])[1] < d]
    if not rows:
        return []
    periods = [f"FY{r['fiscal_year']}" + (f" Q{r['fiscal_quarter']}" if r["fiscal_quarter"] else "") for r in rows]
    return [RedFlag(symbol, "xbrl_filing_errors", "low",
                    f"Errors found in the company's own XBRL filings: {', '.join(periods)}",
                    [Evidence(None, "data_quality_flags (FinSight cross-checks)", "config/known_data_issues.yaml",
                              f"{sum(r['n'] for r in rows)} affected figures")])]


def related_party(conn, symbol, d):
    """AOC-2 disclosures of related-party contracts NOT at arm's length, in the latest annual report public by d
    (only the 5 companies with documents; finsight/analysis/related_party.py)."""
    from finsight.analysis.related_party import rpt_checks

    checks = rpt_checks(conn, [symbol], as_of=d)
    if not checks or checks[-1].status != "disclosed":
        return []
    c = checks[-1]
    return [RedFlag(symbol, "rpt_not_at_arms_length", "high",
                    f"Related-party contract(s) not at arm's length disclosed in the FY{c.fiscal_year} annual report",
                    [Evidence(c.known_at, "annual report (AOC-2)", f"{c.path} p.{q.page}", q.text)
                     for q in c.non_arms_length])]


RULES = [auditor_exits, modified_opinion, auditor_firm_change, promoter_encumbrance, promoter_stake_drop,
         exchange_queries, board_compliance, filing_errors, related_party]


def red_flags(conn: Connection, symbol: str, as_of: date | None = None) -> list[RedFlag]:
    d = as_of or date.today()
    flags = [f for rule in RULES for f in rule(conn, symbol, d)]
    return sorted(flags, key=lambda f: -SEVERITY_POINTS[f.severity])


def risk_panel(conn: Connection, as_of: date | None = None) -> list[dict]:
    """All companies, highest score first. Score = 3 per high, 2 per medium, 1 per low flag."""
    syms = [s for (s,) in conn.execute(text("SELECT symbol FROM companies ORDER BY symbol"))]
    out = []
    for s in syms:
        fl = red_flags(conn, s, as_of)
        out.append({"symbol": s, "score": sum(SEVERITY_POINTS[f.severity] for f in fl),
                    "high": sum(f.severity == "high" for f in fl), "flags": fl})
    return sorted(out, key=lambda r: (-r["score"], r["symbol"]))
