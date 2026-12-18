// One company: KPI tiles that count up, animated charts with table views, and tabs for governance, the guidance
// record, the latest call and report changes. Everything comes from GET /companies/{symbol} (point in time).
import {
  $, $$, api, asOfParam, esc, h, icon, state, SEG, tabs, animateCounters, crore, pct, indian, initials, showPage, stagger, docName, API_BASE,
} from "../lib.js";
import { chartCard, tableHtml, groupedBars, lines, divergingBars, ring } from "../charts.js";
import { marketData, move, spark, shortDate } from "../market.js";

const C1 = "var(--seg-it)", C2 = "var(--seg-fin)";

function delta(v, unit = "%") {
  if (v === null || v === undefined) return "";
  const cls = v > 0.05 ? "up" : v < -0.05 ? "down" : "flat";
  return `<span class="delta ${cls}">${icon(v >= 0 ? "up" : "down", 12)}${esc(Math.abs(v).toFixed(1))}${unit} YoY</span>`;
}
function kpi(label, value, { fmt = "indian", nd = 0, unit = "", sub = "", color = "var(--accent)" } = {}) {
  const has = value !== null && value !== undefined;
  return `<div class="card kpi" style="--kpi-c:${color}"><div class="label">${esc(label)}</div>
    <div class="value">${unit === "₹" ? "₹" : ""}<span ${has ? `data-count="${value}" data-fmt="${fmt}" data-nd="${nd}"` : ""}>${has ? "0" : "n/a"}</span>${unit === "cr" || unit === "₹" ? "<small>cr</small>" : ""}</div>
    <div class="foot">${sub}</div></div>`;
}

export async function render(page, symbol) {
  page.innerHTML = `<div class="skeleton" style="height:90px;margin-top:20px"></div>
    <div class="grid g5" style="margin-top:20px">${'<div class="skeleton" style="height:120px"></div>'.repeat(5)}</div>
    <div class="grid g2" style="margin-top:16px"><div class="skeleton" style="height:300px"></div><div class="skeleton" style="height:300px"></div></div>
    <p class="faint" style="margin-top:14px">${icon("clock", 14)} The first load of a company runs the analysis engines; later loads are cached.</p>`;
  let d;
  try { d = await api(`/companies/${encodeURIComponent(symbol)}`, asOfParam()); }
  catch (e) { page.innerHTML = `<div class="card" style="margin-top:30px">${icon("alert")} ${esc(e.message)}</div>`; return; }
  const c = d.company, fin = d.financials, color = SEG[c.segment];
  const last = fin.annual[fin.annual.length - 1];

  page.innerHTML = `
    <div class="co-hero">
      <div class="avatar lg" style="--c:${color}">${esc(initials(c.symbol))}</div>
      <div><h1 class="title">${esc(c.name)}</h1>
        <div class="meta"><span class="pill"><i class="seg-dot" style="background:${color}"></i>${esc(c.segment)}</span>
          <span class="pill">${esc(c.symbol)}</span><span class="pill ${state.asOf ? "warn" : ""}">${icon("clock", 12)} as of ${esc(d.as_of)}</span>
          ${c.doc_coverage ? `<span class="pill info">${icon("doc", 12)} annual reports + call transcripts</span>` : '<span class="pill">figures + governance only</span>'}</div></div>
      <div class="actions">
        <button class="btn primary" id="ask-co">${icon("ask", 16)} Ask about ${esc(c.name.split(" ")[0])}</button>
        <a class="btn" href="${API_BASE}/companies/${esc(c.symbol)}/note.pdf${state.asOf ? `?as_of=${esc(state.asOf)}` : ""}" target="_blank" rel="noopener">${icon("pdf", 16)} Research note</a>
      </div>
    </div>
    ${last ? `<div class="grid g5 stagger" id="kpis" style="margin-top:26px">
      ${kpi(`Revenue ${last.period}`, last.revenue_cr, { unit: "₹", sub: delta(last.revenue_yoy), color: C1 })}
      ${kpi("Net profit", last.net_profit_cr, { unit: "₹", sub: delta(last.net_profit_yoy), color: C2 })}
      ${kpi("Operating margin", last.operating_margin, { fmt: "pct", nd: 1, sub: '<span class="faint">EBIT / revenue</span>', color: "var(--accent)" })}
      ${kpi("Net margin", last.net_margin, { fmt: "pct", nd: 1, sub: '<span class="faint">profit / revenue</span>', color: "var(--accent-2)" })}
      ${kpi("Return on equity", last.roe, { fmt: "pct", nd: 1, sub: '<span class="faint">on average equity</span>', color: "var(--seg-ai)" })}
    </div>` : '<div class="card" style="margin-top:20px">No financial figures known on this date.</div>'}
    <div class="grid g2" id="charts" style="margin-top:16px"></div>
    <div id="reactions"></div>
    <div class="tabs" id="tabs">
      <button class="active" data-v="gov">${icon("flag", 15)} Governance</button>
      <button data-v="cred">${icon("check", 15)} Guidance record</button>
      <button data-v="call">${icon("ask", 15)} Latest call</button>
      <button data-v="report">${icon("doc", 15)} Report changes</button>
    </div>
    <div id="panel"></div>
    <p class="faint" style="font-size:12.5px;margin-top:30px">${esc(fin.note || "")}</p>`;

  stagger($("#kpis", page) || h("<div></div>"));
  animateCounters(page);
  marketData().then((m) => {                       // live price block: latest close, 1D move and 60-day sparkline
    const x = m.companies.find((r) => r.symbol === c.symbol), host = $(".co-hero .actions", page);
    if (!x || !host) return;
    host.insertAdjacentHTML("beforebegin", `<div class="px-block" title="Daily closes from Yahoo Finance; moves use adjusted closes">
      <div><div class="px-last num">₹${esc(indian(x.last, 2))}</div>
        <div class="px-sub">${move(x.chg["1D"])}<span class="faint">1D · close ${esc(shortDate(x.date))}</span></div>
        <div class="px-sub">${["1W", "1M", "1Y"].map((w) => `<span class="faint">${w}</span>${move(x.chg[w], { arrow: false, nd: 1 })}`).join(" ")}</div></div>
      <div>${spark(x.spark, { w: 180, h: 54, cls: "wide" })}<div class="spark-cap">60 trading days</div></div></div>`);
  }).catch(() => {});
  $("#ask-co", page).addEventListener("click", () => window.finsightAsk(`How did ${c.name}'s revenue and margins change in the latest year${c.doc_coverage ? ", and what did management say?" : "?"}`));

  // charts
  const charts = $("#charts", page);
  if (fin.annual.length) {
    const cats = fin.annual.map((r) => r.period);
    const b = groupedBars({ categories: cats, series: [
      { label: "Revenue", color: C1, values: fin.annual.map((r) => r.revenue_cr) },
      { label: "Net profit", color: C2, values: fin.annual.map((r) => r.net_profit_cr) }], fmtV: (v) => crore(v) });
    const card = chartCard({ title: `${icon("chart", 15)} Revenue and net profit (₹ crore)`, legend: [{ label: "Revenue", color: C1 }, { label: "Net profit", color: C2 }],
      svg: b.svg, table: tableHtml(["Year", "Revenue (₹ cr)", "Net profit (₹ cr)", "Revenue YoY"], fin.annual.map((r) => [r.period, indian(r.revenue_cr), indian(r.net_profit_cr), pct(r.revenue_yoy)])) });
    charts.append(card); b.wire(card);
  }
  if (fin.quarterly.length) {
    const cats = fin.quarterly.map((r) => r.period);
    const l = lines({ categories: cats, series: [
      { label: "Operating", color: "var(--accent)", values: fin.quarterly.map((r) => r.operating_margin) },
      { label: "Net", color: C2, values: fin.quarterly.map((r) => r.net_margin) }], fmtY: (v) => `${v}%`, fmtV: (v) => pct(v) });
    const card = chartCard({ title: `${icon("chart", 15)} Quarterly margins (%)`, legend: [{ label: "Operating margin", color: "var(--accent)", line: true }, { label: "Net margin", color: C2, line: true }],
      svg: l.svg, table: tableHtml(["Quarter", "Operating margin", "Net margin", "Revenue (₹ cr)"], fin.quarterly.map((r) => [r.period, pct(r.operating_margin), pct(r.net_margin), indian(r.revenue_cr)])) });
    charts.append(card); l.wire(card);
  }
  const p = d.prices;
  if (p.series?.length) priceChart(charts, p, c, color);
  const rr = d.results_reactions || [];
  if (rr.length) {
    const rows = rr.filter((r) => r.car_m1_p1 !== null && r.car_m1_p1 !== undefined).map((r) => ({
      label: r.results, value: r.car_m1_p1, tipLabel: "abnormal return, day -1 to +1",
      tipExtra: `<div class="row"><span>published</span><b>${esc(r.published)}</b></div><div class="row"><span>t-stat</span><b>${esc(r.t === null ? "n/a" : r.t.toFixed(2))}</b></div>` }));
    if (rows.length) {
      const b = divergingBars({ rows, width: fullWidth($("#reactions", page)), fmtV:(v) => `${v > 0 ? "+" : ""}${v.toFixed(1)}%` });
      const card = chartCard({ title: `${icon("chart", 15)} How the share price reacted to each results day (abnormal return vs NIFTY IT)`,
        svg: b.svg, table: tableHtml(["Results", "Published", "Day -1..+1", "t-stat", "Day +2..+10"], rr.map((r) => [r.results, r.published, pct(r.car_m1_p1), r.t === null ? "n/a" : r.t.toFixed(2), pct(r.car_p2_p10)])),
        note: "Market model against NIFTY IT; blue = above the market, orange = below." });
      card.style.marginTop = "16px";
      $("#reactions", page).append(card); b.wire(card);
    }
  }

  // tabs
  const panel = $("#panel", page);
  const show = (v) => {
    panel.innerHTML = "";
    const el = h('<div class="tab-panel"></div>');
    panel.append(el);
    ({ gov, cred, call, report })[v](el, d);
  };
  tabs($("#tabs", page), show);
  show("gov");
}

function noDocs(el, d) {
  el.innerHTML = `<div class="card"><div class="empty-ok" style="color:var(--text-2)">${icon("doc", 40)}<div>${esc(d.documents_note || "No documents for this company.")}</div>
    <div class="faint" style="font-size:13px">FinSight declines commentary questions here rather than guess. Figures and governance are still available.</div></div></div>`;
}

function gov(el, d) {
  const g = d.governance || {};
  const flags = g.flags || [];
  const rpt = g.promoter_rpt;
  el.innerHTML = `<div class="grid g2">
    <div>${flags.length ? flags.map((f, i) => `<div class="flag" style="animation-delay:${i * 60}ms"><div class="sev ${esc(f.severity)}">${icon("flag", 17)}</div>
        <div><b>${esc(f.title)}</b> <span class="pill ${f.severity === "high" ? "bad" : f.severity === "medium" ? "warn" : "info"}">${esc(f.severity)}</span>
        ${(f.evidence || []).map((e) => `<div class="muted" style="font-size:13px;margin-top:6px">${esc(e.date || "")} · ${esc(e.source || "")} · ${esc(e.detail || "")}</div>`).join("")}</div></div>`).join("")
      : `<div class="card"><div class="empty-ok"><svg viewBox="0 0 54 54" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round"><circle cx="27" cy="27" r="24"/><path d="M16 28l8 8 14-16"/></svg>
         <b style="color:var(--text)">No red flags</b><div>${esc(g.rules || 9)} governance rules checked: pledges, auditor changes and qualifications, related-party disclosures and more.</div></div></div>`}</div>
    <div>${rpt ? promoterCard(rpt) : ""}</div></div>`;
  el.querySelectorAll("[data-open]").forEach((b) => b.addEventListener("click", () => showPage(b.dataset.path, Number(b.dataset.p), (b.dataset.values || "").split(",").filter(Boolean))));
}
function promoterCard(r) {
  const lines = Object.entries(r.lines_crore || {});
  return `<div class="card"><div class="card-title">${icon("companies", 15)} Related-party transactions with the promoter group · FY${esc(r.fiscal_year || "")}</div>
    <p class="muted" style="margin-top:0;font-size:14px">${esc(r.text || "")}</p>
    ${lines.length ? `<div class="table-wrap"><table class="t"><thead><tr><th>Line</th><th class="r">₹ crore</th></tr></thead><tbody>${lines.map(([k, v]) =>
      `<tr><td>${esc(k.replace(/_/g, " "))}</td><td class="r">${esc(indian(v))}</td></tr>`).join("")}</tbody></table></div>` : ""}
    ${r.path && r.page ? `<button class="btn" style="margin-top:12px" data-open data-path="${esc(r.path)}" data-p="${esc(r.page)}" data-values="${esc(lines.map(([, v]) => v).join(","))}">${icon("doc", 15)} See it on page ${esc(r.page)}</button>` : ""}</div>`;
}

function cred(el, d) {
  const cr = d.credibility;
  if (!cr) return noDocs(el, d);
  const s = cr.summary;
  el.innerHTML = `<div class="grid" style="grid-template-columns:260px 1fr;align-items:start" id="cr"></div>`;
  const box = el.querySelector("#cr");
  const left = h(`<div class="card" style="display:grid;place-items:center;gap:12px;text-align:center"></div>`);
  if (s && s.scored) {
    left.append(ring(s.hit_rate, { center: `${s.hits}/${s.scored}`, sub: "guidance met", color: "var(--good)" }));
    left.append(h(`<div class="muted" style="font-size:13px">${esc(s.statements)} statements extracted from the calls; ${esc(s.pending)} still pending; ${esc(s.misses_above || 0)} of the misses were beats.</div>`));
  } else left.append(h('<div class="muted">No guidance has been scored yet.</div>'));
  box.append(left);
  const rows = (cr.statements || []).map((x) => {
    const st = x.status === "hit" ? "good" : x.status === "pending" ? "" : "bad";
    const range = x.low === null && x.high === null ? "–" : x.high === null || x.low === x.high ? `${x.low ?? x.high}` : x.low === null ? `up to ${x.high}` : `${x.low} to ${x.high}`;
    return `<tr><td><b>${esc(x.metric.replace(/_/g, " "))}</b><div class="faint" style="font-size:12px">FY${esc(x.target_fy)} · given in ${esc(x.given_in)}</div></td>
      <td class="r">${esc(range)}</td><td class="r">${esc(x.actual ?? "–")}</td><td><span class="pill ${st}">${esc(x.status)}</span></td>
      <td><button class="btn" style="padding:4px 9px;font-size:12px" data-path="${esc(x.path)}" data-p="${esc(x.page)}" title="${esc(x.quote)}">${icon("doc", 13)} p.${esc(x.page)}</button></td></tr>`;
  }).join("");
  box.append(h(`<div class="card"><div class="card-title">${icon("check", 15)} What management guided, and what happened</div>
    <div class="table-wrap"><table class="t"><thead><tr><th>Guidance</th><th class="r">Range</th><th class="r">Actual</th><th>Result</th><th>Source</th></tr></thead><tbody>${rows}</tbody></table></div></div>`));
  el.querySelectorAll("[data-p]").forEach((b) => b.addEventListener("click", () => showPage(b.dataset.path, Number(b.dataset.p), [], `Guidance quote · ${docName(b.dataset.path)}`)));
}

function call(el, d) {
  const lc = d.latest_call;
  if (!lc) return noDocs(el, d);
  const t = lc.tone || {};
  const bar = (label, a, b, colA, colB) => `<div style="margin:10px 0"><div class="muted" style="font-size:13px;display:flex;justify-content:space-between"><span>${esc(label)}</span>
    <span class="num">${pct(a * 100)} <span class="faint">vs ${pct(b * 100)} last call</span></span></div>
    <div class="bar-mini" style="margin-top:6px"><i style="width:${(a * 100).toFixed(1)}%;background:${colA}"></i></div>
    <div class="bar-mini" style="margin-top:4px;opacity:.45"><i style="width:${(b * 100).toFixed(1)}%;background:${colB}"></i></div></div>`;
  const quotes = (arr, label) => (arr || []).map((q) => `<div class="flag"><div class="sev low">${icon("ask", 16)}</div><div><div class="faint" style="font-size:12px">${esc(label)} · p.${esc(q.page)} · ${esc((q.speakers || []).join(", "))}</div>
    <div class="quote">${esc(q.text)}</div></div></div>`).join("");
  el.innerHTML = `<div class="grid g2">
    <div class="card"><div class="card-title">${icon("ask", 15)} ${esc(lc.call)} call vs ${esc(lc.previous)} · published ${esc(lc.published)}</div>
      ${t.call ? bar("Positive sentences", t.call.positive, t.previous.positive, "var(--good)", "var(--good)") + bar("Negative sentences", t.call.negative, t.previous.negative, "var(--bad)", "var(--bad)") : ""}
      <div class="faint" style="font-size:12px">Tone from FinSight's sentiment model over ${esc(t.call?.sentences ?? "")} management sentences.</div>
      <div class="card-title" style="margin-top:18px">${icon("check", 15)} Guidance, now vs last call</div>
      ${(lc.guidance || []).map((g) => `<div style="display:flex;gap:10px;align-items:center;padding:8px 0;border-top:1px dashed var(--border)">
        <b style="flex:1">${esc(g.metric.replace(/_/g, " "))} FY${esc(g.target_fy)}</b><span class="num">${esc(g.before ?? "–")} → <b>${esc(g.now)}</b></span>
        <span class="pill ${g.change === "unchanged" ? "" : g.change === "raised" ? "good" : "warn"}">${esc(g.change)}</span></div>`).join("") || '<div class="muted">No guidance statements.</div>'}
    </div>
    <div><div class="card-title">${icon("plan", 15)} New this call</div>${quotes(lc.new_topics, "new topic")}
      <div class="card-title" style="margin-top:16px">${icon("x", 15)} Dropped since last call</div>${quotes(lc.dropped_topics, "dropped")}</div></div>`;
}

function report(el, d) {
  const r = d.report_change;
  if (!r) return noDocs(el, d);
  const secs = Object.entries(r.sections || {});
  el.innerHTML = `<div class="grid g3 stagger">
      <div class="card kpi"><div class="label">Whole report, word overlap</div><div class="value"><span data-count="${(r.whole_report?.jaccard ?? 0) * 100}" data-fmt="pct" data-nd="1">0</span></div><div class="foot">${esc(r.from)} → ${esc(r.to)}</div></div>
      <div class="card kpi"><div class="label">Passages new or rewritten</div><div class="value"><span data-count="${r.passages?.new_or_rewritten ?? 0}">0</span></div><div class="foot">${esc(pct((r.passages?.share_new ?? 0) * 100))} of the new report</div></div>
      <div class="card kpi"><div class="label">Passages removed</div><div class="value"><span data-count="${r.passages?.removed ?? 0}">0</span></div><div class="foot">similarity below ${esc(r.passages?.threshold ?? "")}</div></div></div>
    <div class="card" style="margin-top:16px"><div class="card-title">${icon("doc", 15)} Section by section ("Lazy Prices": changes in risk and MD&A sections)</div>
      ${secs.map(([k, v]) => `<div style="display:grid;grid-template-columns:160px 1fr 140px;gap:14px;align-items:center;padding:8px 0;border-top:1px dashed var(--border)">
        <b>${esc({ risk: "Risk", legal: "Legal", mdna: "MD&A" }[k] || k)}</b>
        ${v.jaccard !== undefined ? `<div class="bar-mini"><i style="width:${(v.jaccard * 100).toFixed(1)}%"></i></div><span class="num muted">${pct(v.jaccard * 100)} overlap · ${esc(v.new_or_rewritten)} rewritten</span>`
          : `<span class="faint" style="grid-column:span 2">${esc(v.coverage)}</span>`}</div>`).join("")}
    </div>
    <h2 class="section">${icon("doc", 16)} Most changed passages</h2>
    ${(r.most_changed || []).map((x) => `<div class="flag"><div class="sev medium">${icon("doc", 16)}</div><div style="min-width:0"><div class="faint" style="font-size:12px">p.${esc(x.page)} · ${esc(x.section || "")} · closest old passage ${esc(pct(x.best_match_similarity * 100))} similar</div>
      <div class="quote" style="font-style:normal">${esc(x.text)}</div><button class="btn" style="padding:4px 9px;font-size:12px" data-path="${esc(r.documents?.[String(r.to).replace("FY", "")] || "")}" data-p="${esc(x.page)}">${icon("doc", 13)} Open p.${esc(x.page)}</button></div></div>`).join("")}`;
  animateCounters(el);
  el.querySelectorAll("[data-p]").forEach((b) => b.dataset.path && b.addEventListener("click", () => showPage(b.dataset.path, Number(b.dataset.p))));
}

// Drawing width for a chart that spans the whole row, so its text stays the size of the other charts' text.
function fullWidth(box) { return Math.max(640, Math.round((box?.clientWidth || 1100) - 44)); }

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const monthYear = (iso) => `${MONTHS[Number(iso.slice(5, 7)) - 1]} '${iso.slice(2, 4)}`;

/** Share price vs NIFTY IT with a range switch; each range is rebased to 100 at its own first week. */
function priceChart(grid, p, c, color) {
  const all = p.series;
  const RANGES = [["6M", 26], ["1Y", 52], ["2Y", 104], ["All", Infinity]];
  const card = h(`<div class="card" style="grid-column:1 / -1">
    <div class="card-title"><span class="grow">${icon("chart", 15)} Share price vs NIFTY IT</span>
      <div class="range" role="group" aria-label="Time range">${RANGES.map(([k], i) => `<button data-i="${i}" class="${k === "All" ? "active" : ""}">${k}</button>`).join("")}</div>
      <button class="icon-btn sm tbl-toggle" title="Show as a table" aria-label="Show as a table">${icon("table", 15)}</button></div>
    <div class="legend"><span><i class="ln" style="background:${color}"></i>${esc(c.symbol)}</span><span><i class="ln" style="background:var(--text-3)"></i>NIFTY IT</span></div>
    <div class="chart-stats"></div>
    <div class="c-body"></div><div class="c-table" hidden></div>
    <div class="faint" style="font-size:12px;margin-top:8px">${esc(p.note || "")} Each range is rebased to 100 at its first week.</div></div>`);
  grid.append(card);
  const sign = (v) => `${v > 0 ? "+" : ""}${v.toFixed(1)}%`;
  const draw = (weeks) => {
    const s = all.slice(Math.max(0, all.length - weeks));
    const b0 = s.find((x) => x.company !== null)?.company, n0 = s.find((x) => x.nifty_it !== null)?.nifty_it;
    const co = s.map((x) => (x.company === null || !b0 ? null : (100 * x.company) / b0));
    const ni = s.map((x) => (x.nifty_it === null || !n0 ? null : (100 * x.nifty_it) / n0));
    const lastOf = (a) => [...a].reverse().find((v) => v !== null);
    const lc = lastOf(co) - 100, ln = lastOf(ni) - 100, gap = lc - ln;
    $(".chart-stats", card).innerHTML = `<span><b>${esc(sign(lc))}</b>${esc(c.symbol)}</span><span><b>${esc(sign(ln))}</b>NIFTY IT</span>
      <span><b style="color:${gap >= 0 ? "var(--good)" : "var(--bad)"}">${esc(sign(gap))}</b>${gap >= 0 ? "ahead of" : "behind"} the index</span>
      <span>${esc(monthYear(s[0].date))} to ${esc(monthYear(s[s.length - 1].date))}</span>`;
    const l = lines({ categories: s.map((x) => x.date), width: fullWidth($(".c-body", card)), height: 300, fmtX: monthYear,
      series: [{ label: c.symbol, color, values: co }, { label: "NIFTY IT", color: "var(--text-3)", values: ni }], fmtV: (v) => v.toFixed(1) });
    $(".c-body", card).innerHTML = l.svg;
    $(".c-table", card).innerHTML = tableHtml(["Week", c.symbol, "NIFTY IT"],
      s.map((x, i) => [x.date, co[i] === null ? "n/a" : co[i].toFixed(1), ni[i] === null ? "n/a" : ni[i].toFixed(1)])
        .filter((_, i, a) => i % 4 === 0 || i === a.length - 1));
    l.wire(card);
  };
  $(".range", card).addEventListener("click", (e) => {
    const b = e.target.closest("button[data-i]");
    if (!b) return;
    $$(".range button", card).forEach((x) => x.classList.toggle("active", x === b));
    draw(RANGES[Number(b.dataset.i)][1]);
  });
  const btn = $(".tbl-toggle", card);
  btn.addEventListener("click", () => {
    const tbl = $(".c-table", card), body = $(".c-body", card), showTable = tbl.hidden;
    tbl.hidden = !showTable; body.hidden = showTable;
    btn.innerHTML = icon(showTable ? "chart" : "table", 15);
  });
  draw(Infinity);
}
