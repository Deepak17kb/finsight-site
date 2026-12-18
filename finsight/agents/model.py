"""Model Agent: the Phase 3-4 analysis engines as tools. Each returns its result as text evidence with citations.

Engines built from documents (credibility, evasiveness, report changes) only ever run for companies with
documents; the Planner decides that from ``companies.doc_coverage``.
"""

from __future__ import annotations

import time
from datetime import date, timedelta
import pandas as pd
from sqlalchemy import Connection, text

from finsight.agents.schemas import Evidence, LLMCall, Task, ToolCall


def _pct(v, nd: int = 2) -> str:
    return "n/a" if v is None or pd.isna(v) else f"{float(v) * 100:.{nd}f}%"


def _ev(tool: str, symbols: list[str], label: str, body: str, citation: str) -> Evidence:
    return Evidence(id="", agent="model", tool=tool, symbols=symbols, kind="engine", label=label, text=body,
                    citation=citation)


# ---------------------------------------------------------------------------------------------- red flags --
def red_flags_evidence(conn: Connection, symbols: list[str], as_of: date | None) -> list[Evidence]:
    from finsight.analysis.governance_flags import RULES, red_flags, risk_panel

    d = as_of or date.today()
    rules = ", ".join(r.__name__ for r in RULES)
    head = (f"Governance red-flag engine: {len(RULES)} transparent rules ({rules}) over exchange governance filings "
            f"and annual-report related-party disclosures, as known on {d}. Severity: high, medium, low.")
    cite = f"FinSight governance red-flag engine (finsight/analysis/governance_flags.py), as of {d}"
    if not symbols:
        panel = risk_panel(conn, d)
        flagged = [p for p in panel if p["flags"]]
        lines = [f"{p['symbol']}: score {p['score']} ({len(p['flags'])} flags, {p['high']} high): "
                 + "; ".join(f"[{f.severity}] {f.title}" for f in p["flags"][:4]) for p in flagged[:12]]
        body = (f"{head}\nScore = 3 per high, 2 per medium, 1 per low flag. {len(flagged)} of {len(panel)} companies "
                f"have at least one flag; the others have none.\n" + "\n".join(lines))
        return [_ev("red_flags", [], "governance red flags, all companies", body, cite)]
    out = []
    for s in symbols:
        fl = red_flags(conn, s, d)
        if not fl:
            body = f"{head}\n{s}: no rule raised a flag."
        else:
            lines = []
            for f in fl:
                ev = "; ".join(f"{e.date or 'n.d.'} {e.source}: {e.detail[:220]}" + (f" ({e.ref})" if e.ref else "")
                               for e in f.evidence[:3])
                lines.append(f"[{f.severity}] {f.title}. Evidence: {ev}")
            body = f"{head}\n{s}: {len(fl)} flags.\n" + "\n".join(lines)
        out.append(_ev("red_flags", [s], f"governance red flags for {s}", body, cite))
        out.extend(promoter_rpt_evidence(conn, s, as_of))
    return out


def promoter_rpt_evidence(conn: Connection, symbol: str, as_of: date | None) -> list[Evidence]:
    """Size of related-party transactions with the promoter group, from the newest annual report (5 companies with
    documents only; finsight/analysis/promoter_rpt.py)."""
    from finsight.analysis import promoter_rpt as pr

    r = pr.latest(conn, symbol, as_of)
    if r is None:
        return []
    return [_ev("red_flags", [symbol], f"promoter-group related-party transactions for {symbol}", pr.describe(r),
                pr.citation(r))]


# --------------------------------------------------------------------------------------- results reaction --
def reactions(conn: Connection, symbols: list[str]) -> pd.DataFrame:
    from finsight.analysis.event_study import results_reactions

    return results_reactions(conn, symbols or None)


def results_reaction_evidence(conn: Connection, symbols: list[str], as_of: date | None) -> list[Evidence]:
    from finsight.analysis.event_study import MARKET

    df = reactions(conn, symbols)
    d = as_of or date.today()
    head = (f"Event study (market model vs the {MARKET.replace('_', ' ')} index, estimated over trading days -250 to -21 "
            "before each results publication). CAR = cumulative abnormal return of the stock; t = CAR divided by its "
            "standard error (|t| above about 2 is unusual). revenue_yoy = the quarter's revenue growth as known that day.")
    cite = "FinSight event-study engine (finsight/analysis/event_study.py), prices from NSE via yfinance"
    if df.empty:
        return [_ev("results_reaction", symbols, "results reactions", head + "\nNo results events with enough price history.", cite)]
    df = df[pd.to_datetime(df["day0"]) <= pd.Timestamp(d - timedelta(days=15))].sort_values("event_date")
    if symbols:
        df = df.groupby("symbol").tail(4)
    else:
        df = df.groupby("symbol").tail(1).sort_values("car_m1_p1", ascending=False)
    lines = ["symbol | quarter | results published | CAR day -1 to +1 | t | CAR day 0 to +1 | CAR day +2 to +10 | revenue_yoy"]
    for r in df.itertuples():
        lines.append(f"{r.symbol} | Q{r.fiscal_quarter} FY{r.fiscal_year} | {r.event_date} | {_pct(r.car_m1_p1)} | "
                     f"{r.t_car_m1_p1:.2f} | {_pct(r.car_0_p1)} | {_pct(r.car_p2_p10)} | {_pct(r.growth_yoy, 1)}")
    return [_ev("results_reaction", symbols, "share-price reaction to results", head + "\n" + "\n".join(lines), cite)]


# ------------------------------------------------------------------------------------------- credibility --
def credibility_evidence(conn: Connection, symbols: list[str], as_of: date | None) -> list[Evidence]:
    from finsight.analysis.credibility import load_items, score, summarise

    s = score(load_items(conn, as_of))
    if symbols:
        s = s[s["symbol"].isin(symbols)]
    head = ("Management credibility: guidance ranges stated on earnings calls (extracted, then checked mechanically "
            "against the quote) compared with the first actual reported for that year. hit = the actual fell inside "
            "the guided range. Percentages are the metric's own units (growth or margin in %).")
    out = []
    summ = summarise(s)
    for r in summ.itertuples():
        g = s[s["symbol"] == r.symbol]
        lines = [f"{r.symbol}: {r.statements} guidance statements, {r.scored} scored, {r.hits} hits"
                 + (f" (hit rate {r.hit_rate * 100:.1f}%)" if r.hit_rate is not None and not pd.isna(r.hit_rate) else "")
                 + f", {r.misses_above} misses where the actual beat the range, {r.pending} pending."]
        for x in g.sort_values("given_known_at").tail(10).itertuples():
            act = "pending" if x.actual is None or pd.isna(x.actual) else f"actual {x.actual:g}% (page {x.actual_page} of {x.actual_path})"
            lines.append(f"- {x.metric} ({x.basis}) for FY{x.target_fy}, given in the {x.given_in} call (page {x.page} of "
                         f"{x.path}): {x.low:g}% to {x.high:g}%; {act}; status {x.status}. Quote: \"{x.quote[:200]}\"")
        out.append(_ev("credibility", [r.symbol], f"management credibility for {r.symbol}", head + "\n" + "\n".join(lines),
                       "FinSight credibility engine (finsight/analysis/credibility.py) over earnings-call transcripts"))
    if not out:
        out.append(_ev("credibility", symbols, "management credibility", head + "\nNo guidance statements stored.",
                       "FinSight credibility engine"))
    return out


# ------------------------------------------------------------------------------------------- evasiveness --
_QA: dict[tuple[str, int], pd.DataFrame] = {}


def _qa_frame(conn: Connection, rules_version: int) -> pd.DataFrame:
    """Every covered company's Q&A pairs, scored once per process: the relevance cutoff is a quantile over all of
    them, so it must not be recomputed on one company's pairs."""
    from finsight.analysis.evasiveness import analyse

    key = (str(conn.engine.url.database), rules_version)
    if key not in _QA:
        _QA[key] = analyse(conn, None)
    return _QA[key]


def evasiveness_evidence(conn: Connection, symbols: list[str], as_of: date | None) -> list[Evidence]:
    from finsight.analysis.evasiveness import LOW_RELEVANCE_QUANTILE, RULES_VERSION

    df = _qa_frame(conn, RULES_VERSION)
    if as_of is not None and not df.empty:
        df = df[pd.to_datetime(df["call_date"]) <= pd.Timestamp(as_of)]
    head = ("Q&A evasiveness detector: analyst questions paired with management's answers on earnings calls. An answer "
            f"is flagged 'possibly evasive' when its relevance to the question (cross-encoder) is in the bottom "
            f"{LOW_RELEVANCE_QUANTILE:.0%} AND it uses non-answer language or is short without a direct yes/no. "
            "On a hand check of flagged answers not used to write the rules, 4 of 7 were judged evasive, so a flag is "
            "a pointer to read, not a verdict.")
    out = []
    names = symbols or (sorted(df["symbol"].unique()) if not df.empty else [])
    for s in names:
        g = df[df["symbol"] == s]
        f = g[g["possibly_evasive"]].sort_values("call_date", ascending=False)
        lines = [f"{s}: {len(f)} of {len(g)} analyst questions flagged across {g['path'].nunique()} calls."]
        for r in f.head(6).itertuples():
            why = r.deflect_phrase if isinstance(r.deflect_phrase, str) and r.deflect_phrase else f"short answer ({r.answer_words} words)"
            lines.append(f"- Q{r.fiscal_quarter} FY{r.fiscal_year} call, {r.analyst} (page {r.q_page} of {r.path}): "
                         f"\"{r.question[:220]}\" Answer by {', '.join(r.answerers)} (page {r.a_page}): "
                         f"\"{r.answer[:260]}\" Reason: {why}.")
        out.append(_ev("evasiveness", [s], f"possibly evasive answers, {s}", head + "\n" + "\n".join(lines),
                       "FinSight evasiveness detector (finsight/analysis/evasiveness.py) over earnings-call transcripts"))
    return out


# ----------------------------------------------------------------------------------------- report change --
def report_change_evidence(conn: Connection, symbols: list[str], as_of: date | None) -> list[Evidence]:
    from finsight.agents.planner import fiscal_years
    from finsight.analysis.report_diff import compare

    out = []
    syms = symbols or [s for (s,) in conn.execute(text("SELECT symbol FROM companies WHERE doc_coverage ORDER BY 1"))]
    for s in syms:
        years = [y for (y,) in conn.execute(text(
            """SELECT DISTINCT fiscal_year FROM documents WHERE symbol = :s AND doc_type = 'annual_report' AND is_current
               AND (CAST(:d AS date) IS NULL OR known_at <= :d) ORDER BY 1"""), {"s": s, "d": as_of})]
        if len(years) < 2:
            out.append(_ev("report_change", [s], f"annual-report changes, {s}",
                           f"{s}: fewer than two annual reports available, so no comparison.", "FinSight report-change engine"))
            continue
        res = compare(conn, s, years[-2], years[-1])
        if res is None:
            continue
        lines = [f"{s}: FY{years[-2]} annual report ({res['documents'][str(years[-2])]}) vs FY{years[-1]} "
                 f"({res['documents'][str(years[-1])]}). Whole-report similarity: cosine {res['whole_report']['cosine_tf']}, "
                 f"Jaccard {res['whole_report']['jaccard']}. {res['passages']['new_or_rewritten']} passages have no close "
                 f"counterpart in the earlier report ({res['passages']['share_new'] * 100:.1f}% of the new report); "
                 f"{res['passages']['removed']} earlier passages were dropped."]
        for k, sec in res["sections"].items():
            if "cosine_tf" in sec:
                lines.append(f"- {k} sections ({sec['coverage']}): cosine {sec['cosine_tf']}, "
                             f"{sec['new_or_rewritten']} new or rewritten passages.")
                for ex in sec["examples"][:2]:
                    lines.append(f"  - page {ex['page']} ({ex['section']}): \"{ex['text'][:240]}\"")
            else:
                lines.append(f"- {k} sections: {sec['coverage']}")
        body = ("Annual-report change detector (in the spirit of Cohen, Malloy and Nguyen, 'Lazy Prices'): passages of "
                "the newer report with no close match (embedding cosine below 0.85) in the older one. Text similarity "
                "is word-count cosine and Jaccard.\n" + "\n".join(lines))
        out.append(_ev("report_change", [s], f"annual-report changes, {s}", body,
                       f"FinSight report-change engine (finsight/analysis/report_diff.py) over {res['documents'][str(years[-1])]}"))
    return out


# --------------------------------------------------------------------------------------------- call diff --
def call_diff_evidence(conn: Connection, symbols: list[str], as_of: date | None, question: str = "") -> list[Evidence]:
    import re

    from finsight.analysis.call_diff import compare_calls

    m = re.search(r"\bQ([1-4])\s*FY\s?'?(20\d{2}|\d{2})\b", question, re.I)
    fy, fq = (int(m.group(2)) if len(m.group(2)) == 4 else 2000 + int(m.group(2)), int(m.group(1))) if m else (None, None)
    syms = symbols or [s for (s,) in conn.execute(text("SELECT symbol FROM companies WHERE doc_coverage ORDER BY 1"))]
    out = []
    for s in syms:
        r = compare_calls(conn, s, fiscal_year=fy, fiscal_quarter=fq, as_of=as_of)
        if r is None:
            out.append(_ev("call_diff", [s], f"earnings-call changes, {s}", f"{s}: no earlier call to compare with.",
                           "FinSight earnings-call diff"))
            continue
        lines = [f"{s}: the {r['call']} earnings call ({r['path']}, public {r['published']}) compared with the "
                 f"{r['previous']} call ({r['previous_path']})."]
        if r["guidance"]:
            lines.append("Guidance stated on the call (checked against its quote):")
            for g in r["guidance"]:
                was = f"; on the {r['previous']} call: {g['before']} (page {g['before_page']})" if "before" in g else ""
                lines.append(f"- {g['metric']} ({g['basis']}) for FY{g['target_fy']}: {g['now']} (page {g['page']}){was}; "
                             f"{g['change']}. Quote: \"{g['quote']}\"")
        else:
            lines.append("No range guidance was extracted from this call.")
        tn, tp = r["tone"]["call"], r["tone"]["previous"]
        if tn and tp:
            lines.append(f"Tone (sentiment model over management sentences): positive {tn['positive'] * 100:.1f}% and "
                         f"negative {tn['negative'] * 100:.1f}% of {tn['sentences']} sentences, against positive "
                         f"{tp['positive'] * 100:.1f}% and negative {tp['negative'] * 100:.1f}% of {tp['sentences']} on the "
                         f"{r['previous']} call.")
        for x in r.get("new_topics", []):
            lines.append(f"- Passage with the least counterpart in the {r['previous']} call (page {x['page']}, "
                         f"{', '.join(x['speakers'])}): \"{x['text'][:260]}\"")
        for x in r.get("dropped_topics", []):
            lines.append(f"- {r['previous']} passage with the least counterpart now (page {x['page']} of "
                         f"{r['previous_path']}): \"{x['text'][:200]}\"")
        head = ("Earnings-call diff: guidance ranges compared call to call, management tone from FinSight's sentiment "
                "model (macro F1 0.75 in cross-validation), and the management passages least like anything in the "
                "other call (ranked by embedding similarity; least similar is not proof that a topic is new).")
        out.append(_ev("call_diff", [s], f"earnings-call changes, {s}", head + "\n" + "\n".join(lines),
                       f"FinSight earnings-call diff (finsight/analysis/call_diff.py) over {r['path']}"))
    return out


ENGINES = {"red_flags": red_flags_evidence, "results_reaction": results_reaction_evidence,
           "credibility": credibility_evidence, "evasiveness": evasiveness_evidence,
           "report_change": report_change_evidence, "call_diff": call_diff_evidence}


def model_tool(conn: Connection, task: Task, as_of: date | None) -> tuple[list[Evidence], ToolCall, list[LLMCall]]:
    t0 = time.time()
    try:
        ev = (call_diff_evidence(conn, task.symbols, as_of, task.question) if task.tool == "call_diff"
              else ENGINES[task.tool](conn, task.symbols, as_of))
    except Exception as e:                       # recorded; the answer goes on without this tool
        return [], ToolCall(agent="model", tool=task.tool, input={"symbols": task.symbols, "as_of": str(as_of)}, ok=False,
                            seconds=round(time.time() - t0, 2), error=f"{type(e).__name__}: {str(e)[:300]}"), []
    return ev, ToolCall(agent="model", tool=task.tool, input={"symbols": task.symbols, "as_of": str(as_of)}, ok=True,
                        seconds=round(time.time() - t0, 2)), []
