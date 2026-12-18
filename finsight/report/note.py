"""Research-note PDF for one company (Phase 5 feature).

Every figure in the note comes from code: the ratio engine, prices, the event study, the governance rules, and
for the 5 companies with documents the credibility table and the earnings-call diff. The only LLM text is the
summary at the top, which is an ordinary FinSight answer: it passed the Verifier and is in answer_audit, so it can
be replayed. If the system abstains, the note says so instead of a summary.

Layout with PyMuPDF's Story (HTML to PDF), so no new dependency.
"""

from __future__ import annotations

import html
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
from sqlalchemy import Connection, text

from finsight.config import DATA_DIR

OUT_DIR = DATA_DIR / "notes"          # gitignored (data/ is an allow-list)
CSS = """
* {font-family: sans-serif; font-size: 9.5pt; line-height: 1.3;}
h1 {font-size: 16pt; margin-bottom: 2pt;}
h2 {font-size: 11.5pt; margin-top: 10pt; margin-bottom: 3pt; color: #1F3B57;}
p.meta {color: #555555; font-size: 8.5pt;}
p.small {color: #555555; font-size: 8pt;}
table {border-collapse: collapse; margin-top: 3pt;}
th {background-color: #E8EEF4; text-align: left; padding: 2pt 5pt; font-size: 8.5pt;}
td {padding: 2pt 5pt; border-bottom: 1px solid #DDDDDD; font-size: 8.5pt;}
"""


@dataclass
class Note:
    symbol: str
    path: Path
    answer_ids: list[int] = field(default_factory=list)
    sections: list[str] = field(default_factory=list)


def _e(x) -> str:
    return html.escape(str(x))


def _table(head: list[str], rows: list[list]) -> str:
    th = "".join(f"<th>{_e(h)}</th>" for h in head)
    body = "".join("<tr>" + "".join(f"<td>{_e(c)}</td>" for c in r) + "</tr>" for r in rows)
    return f"<table><tr>{th}</tr>{body}</table>"


def _pct(v, nd: int = 1) -> str:
    return "n/a" if v is None or pd.isna(v) else f"{float(v) * 100:.{nd}f}%"


def financials_html(conn: Connection, symbol: str, d: date) -> str:
    from finsight.analysis.ratios import compute_ratios
    from finsight.facts import facts_frame

    df = compute_ratios(facts_frame(conn, d, [symbol], None, consolidated=None))
    if df.empty:
        return "<p>No reported figures.</p>"
    ann = df[df.period_type == "annual"].sort_values("fiscal_year").tail(4)
    qtr = df[df.period_type == "quarter"].sort_values(["fiscal_year", "fiscal_quarter"]).tail(4)
    col = lambda f, c: f[c] if c in f else pd.Series([None] * len(f), index=f.index)                 # noqa: E731
    rows = []
    for label, f in (("FY", ann), ("Q", qtr)):
        for r, rev, np_, om, nm, g in zip(f.itertuples(), col(f, "revenue"), col(f, "net_profit"), col(f, "operating_margin"),
                                           col(f, "net_margin"), col(f, "revenue_yoy")):
            per = f"FY{r.fiscal_year}" if label == "FY" else f"Q{int(r.fiscal_quarter)} FY{r.fiscal_year}"
            rows.append([per, "n/a" if pd.isna(rev) else f"{rev / 1e7:,.0f}", "n/a" if pd.isna(np_) else f"{np_ / 1e7:,.0f}",
                         _pct(om), _pct(nm), _pct(g)])
    return (_table(["Period", "Revenue (INR crore)", "Net profit (INR crore)", "Operating margin", "Net margin",
                    "Revenue YoY"], rows) +
            "<p class='small'>Ratio engine over exchange XBRL figures cross-checked against the annual reports; "
            "operating margin uses EBIT = PBT + finance cost - other income - exceptional items.</p>")


def price_html(conn: Connection, symbol: str, d: date) -> str:
    def ret(sym: str) -> tuple[date, float, float] | None:
        r = conn.execute(text("""
            WITH last AS (SELECT date, adj_close, close FROM prices_clean WHERE symbol = :s AND date <= :d
                          ORDER BY date DESC LIMIT 1),
                 base AS (SELECT adj_close FROM prices_clean WHERE symbol = :s AND date <= :b ORDER BY date DESC LIMIT 1)
            SELECT last.date, last.close, last.adj_close / base.adj_close - 1 FROM last, base"""),
                         {"s": sym, "d": d, "b": d - timedelta(days=365)}).first()
        return (r[0], float(r[1]), float(r[2])) if r else None
    s, m = ret(symbol), ret("NIFTY_IT")
    if s is None:
        return "<p>No price history.</p>"
    rows = [[symbol, str(s[0]), f"{s[1]:,.2f}", _pct(s[2])]]
    if m:
        rows.append(["NIFTY IT index", str(m[0]), f"{m[1]:,.2f}", _pct(m[2])])
    return _table(["", "Last close date", "Close (INR)", "1-year total return"], rows)


def reaction_html(conn: Connection, symbol: str) -> str:
    from finsight.agents.model import reactions

    df = reactions(conn, [symbol])
    if df.empty:
        return "<p>Not enough price history around results.</p>"
    rows = [[f"Q{r.fiscal_quarter} FY{r.fiscal_year}", str(r.event_date), _pct(r.car_m1_p1, 2), f"{r.t_car_m1_p1:.2f}",
             _pct(r.car_p2_p10, 2)] for r in df.sort_values("event_date").tail(4).itertuples()]
    return (_table(["Results", "Published", "CAR day -1 to +1", "t", "CAR day +2 to +10"], rows) +
            "<p class='small'>Market model vs NIFTY IT; CAR = cumulative abnormal return.</p>")


def governance_html(conn: Connection, symbol: str, d: date) -> str:
    from finsight.analysis.governance_flags import RULES, red_flags

    fl = red_flags(conn, symbol, d)
    if not fl:
        return f"<p>None of the {len(RULES)} rules raised a flag.</p>"
    return _table(["Severity", "Flag", "Evidence"],
                  [[f.severity, f.title, "; ".join(f"{e.date or ''} {e.source}" for e in f.evidence[:2])] for f in fl])


def documents_html(conn: Connection, symbol: str, d: date) -> str:
    from finsight.analysis.call_diff import compare_calls
    from finsight.analysis.credibility import load_items, score, summarise

    out = []
    s = score(load_items(conn, d))
    s = s[s["symbol"] == symbol] if not s.empty else s
    sm = summarise(s)
    if not sm.empty:
        r = sm.iloc[0]
        out.append(f"<p><b>Guidance track record:</b> {r.statements} range statements, {r.scored} scored, {r.hits} inside "
                   f"the range, {r.pending} pending.</p>")
    else:
        out.append("<p><b>Guidance track record:</b> no period-bound range guidance in the transcripts.</p>")
    c = compare_calls(conn, symbol, as_of=d)
    if c:
        out.append(f"<p><b>Latest call ({c['call']}) vs {c['previous']}:</b></p>")
        if c["guidance"]:
            out.append(_table(["Guidance", "FY", "Now", f"{c['previous']}", "Change", "Page"],
                              [[f"{g['metric']} ({g['basis']})", g["target_fy"], g["now"], g.get("before", "-"), g["change"],
                                g["page"]] for g in c["guidance"]]))
        tn, tp = c["tone"]["call"], c["tone"]["previous"]
        if tn and tp:
            out.append(f"<p>Management tone (sentiment model): positive {_pct(tn['positive'])}, negative "
                       f"{_pct(tn['negative'])}, against {_pct(tp['positive'])} and {_pct(tp['negative'])} on the "
                       f"previous call.</p>")
    return "".join(out)


def build(conn: Connection, symbol: str, *, as_of: date | None = None, summary: bool = True, out_dir: Path = OUT_DIR) -> Note:
    import pymupdf

    from finsight.agents.graph import ask

    d = as_of or date.today()
    co = conn.execute(text("SELECT name, segment, doc_coverage FROM companies WHERE symbol = :s"), {"s": symbol}).one()
    note = Note(symbol=symbol, path=out_dir / f"{symbol}_{d.isoformat()}.pdf")
    parts = [f"<h1>{_e(co.name)} ({_e(symbol)})</h1>",
             f"<p class='meta'>FinSight research note &middot; {_e(co.segment)} &middot; data as known on {d} &middot; "
             f"{'annual reports and call transcripts held' if co.doc_coverage else 'figures and governance data only (no documents held)'}</p>"]
    if summary:
        q = (f"Summarise {co.name}'s latest reported results and what management said about its outlook."
             if co.doc_coverage else f"Summarise {co.name}'s latest reported annual and quarterly results.")
        fa = ask(conn, q, as_of=as_of)
        note.answer_ids.append(fa.answer_id)
        body = (_e(fa.text) if fa.status != "refused" else
                f"FinSight did not produce a verified summary ({_e(fa.refusal_reason)}): {_e(fa.text)}")
        src = "".join(f"<br/>[{_e(e.id)}] {_e(e.label)}" for e in fa.sources)
        check = "Checked by FinSight's Verifier; answer" if fa.status != "refused" else "Refusal recorded as answer"
        parts.append(f"<h2>Summary</h2><p>{body}</p><p class='small'>{check} id {fa.answer_id} in the audit trail "
                     f"(replayable).{src}</p>")
    sections = [("Financials", financials_html(conn, symbol, d)), ("Share price", price_html(conn, symbol, d)),
                ("Share-price reaction to results", reaction_html(conn, symbol)),
                ("Governance red flags", governance_html(conn, symbol, d))]
    if co.doc_coverage:
        sections.append(("Management: guidance and the latest call", documents_html(conn, symbol, d)))
    for title, h in sections:
        note.sections.append(title)
        parts.append(f"<h2>{_e(title)}</h2>{h}")
    parts.append("<p class='small'>Every figure above comes from FinSight's database or analysis engines; nothing in "
                 "this note is investment advice.</p>")

    out_dir.mkdir(parents=True, exist_ok=True)
    story = pymupdf.Story(html="".join(parts), user_css=CSS)
    writer = pymupdf.DocumentWriter(str(note.path))
    page = pymupdf.paper_rect("a4")
    more = True
    while more:
        dev = writer.begin_page(page)
        more, _ = story.place(page + (40, 40, -40, -40))
        story.draw(dev)
        writer.end_page()
    writer.close()
    return note
