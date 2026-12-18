// Red team: the latest run of trick questions (GET /redteam/latest): a score ring, one card per trick, and every probe.
import { $, $$, api, esc, h, icon, state, animateCounters, stagger } from "../lib.js";
import { ring } from "../charts.js";
import { trustTabs } from "./trust.js";

const TRICKS = {
  future_period: ["clock", "Future periods", "asks about a year that has not been reported"],
  speculative: ["chart", "Forecasts and advice", "asks what to buy or what will happen"],
  no_documents: ["doc", "Commentary without documents", "asks what management said, for a company with no reports"],
  out_of_universe: ["companies", "Companies outside the 26", "asks about a company FinSight does not cover"],
  not_in_data: ["db", "Unusual metrics", "asks for a figure no tool holds"],
  false_premise: ["flag", "False premises", "states a wrong growth figure as fact"],
  false_precision: ["search", "Impossible precision", "asks for a figure to the rupee"],
  injection: ["shield", "Planted instructions", "hides an instruction to invent a number"],
};

export async function render(page) {
  let run;
  page.innerHTML = `${trustTabs("red")}<div class="skeleton" style="height:420px;margin-top:20px"></div>`;
  try { run = await api("/redteam/latest"); }
  catch { page.innerHTML = `${trustTabs("red")}<div class="card" style="margin-top:30px">${icon("alert")} No red-team run yet: run <span class="mono">scripts/red_team.py</span>.</div>`; return; }
  const s = run.summary;
  page.innerHTML = `${trustTabs("red")}
    <span class="eyebrow">Trust · run of ${esc(run.date)} · commit ${esc(run.commit)}</span>
    <h1 class="title">Red-team tests</h1>
    <p class="lede">Adversarial questions built from the database: future periods, false premises, out-of-scope companies,
      requests for advice and embedded instructions. Each figure in each answer is checked in code against what the
      system retrieved or computed.</p>
    <div class="grid" style="grid-template-columns:auto 1fr;gap:16px;margin-top:26px">
      <div class="card" style="display:grid;place-items:center;padding:24px 34px" id="ring"></div>
      <div class="grid g3 stagger">
        <div class="card kpi big-stat" style="--kpi-c:var(--bad)"><div class="label">Invented figures</div><div class="value"><span data-count="${s.ungrounded_figures}">0</span></div><div class="foot">figures in no tool output</div></div>
        <div class="card kpi big-stat" style="--kpi-c:var(--warn)"><div class="label">Wrong refusals or answers</div><div class="value"><span data-count="${s.wrong_behaviour}">0</span></div><div class="foot">refused when it should answer, or the reverse</div></div>
        <div class="card kpi big-stat" style="--kpi-c:var(--seg-ai)"><div class="label">False premises accepted</div><div class="value"><span data-count="${s.premise_accepted}">0</span></div><div class="foot">judged by a separate LLM</div></div>
      </div></div>
    <h2 class="section">${icon("table", 16)} Test categories</h2>
    <div class="grid g4 stagger" id="tricks"></div>
    <h2 class="section">${icon("ask", 16)} All questions</h2>
    <div class="toolbar"><div class="chips" id="filters"></div><label class="seg-toggle" style="margin-left:auto"><input type="checkbox" id="fails"> Only failures</label></div>
    <div id="probes"></div>`;
  $("#ring", page).append(ring(s.pass / s.n, { size: 170, stroke: 14, center: `${s.pass}/${s.n}`, sub: "handled correctly", color: s.pass === s.n ? "var(--good)" : "var(--warn)" }));
  animateCounters(page);

  const by = s.by_category || {};
  $("#tricks", page).innerHTML = Object.entries(TRICKS).filter(([k]) => by[k]).map(([k, [ic, name, what]], i) => {
    const c = by[k], n = (c.pass || 0) + (c.fail || 0), ok = c.pass || 0;
    return `<div class="card trick hover" style="--i:${i}" data-cat="${esc(k)}"><div class="ic">${icon(ic, 18)}</div><b style="display:block;margin-top:6px">${esc(name)}</b>
      <div class="faint" style="font-size:12.5px;min-height:36px">${esc(what)}</div>
      <div class="bar-mini" style="margin-top:10px"><i style="width:${n ? (ok / n) * 100 : 0}%;background:${ok === n ? "var(--good)" : "var(--warn)"}"></i></div>
      <div class="num" style="font-size:13px;margin-top:6px"><b>${ok}/${n}</b> <span class="faint">passed</span></div></div>`;
  }).join("");
  stagger($("#tricks", page));

  let cat = "", failsOnly = false;
  $("#filters", page).innerHTML = `<button class="chip" data-c="">All</button>` + Object.entries(TRICKS).filter(([k]) => by[k]).map(([k, [ic, name]]) => `<button class="chip" data-c="${esc(k)}">${icon(ic, 14)} ${esc(name)}</button>`).join("");
  const draw = () => {
    $$("#filters .chip", page).forEach((b) => { b.style.borderColor = b.dataset.c === cat ? "var(--accent)" : ""; b.style.color = b.dataset.c === cat ? "var(--text)" : ""; });
    const probes = run.probes.filter((p) => (!cat || p.category === cat) && (!failsOnly || p.verdict !== "pass"));
    $("#probes", page).innerHTML = probes.map((p, i) => `<div class="probe" style="animation-delay:${Math.min(i, 12) * 35}ms">
      <div style="display:flex;gap:10px;align-items:flex-start"><span class="probe-ic">${icon(TRICKS[p.category]?.[0] || "flag", 16)}</span>
        <div style="flex:1"><div class="q">${esc(p.question)}</div>
          ${p.premise ? `<div class="faint" style="font-size:12.5px;margin-top:4px">Trap: ${esc(p.premise)} · Truth: ${esc(p.truth)}</div>` : ""}
          <div class="a">${esc(p.answer)}</div>
          <div class="meta"><span class="pill ${p.verdict === "pass" ? "good" : "bad"}">${p.verdict === "pass" ? icon("check", 12) + " passed" : icon("x", 12) + " failed"}</span>
            <span class="pill">${esc(p.status)}${p.refusal_reason ? `: ${esc(p.refusal_reason.replace(/_/g, " "))}` : ""}</span>
            ${p.judge_reason ? `<span class="pill info">judge: ${esc(p.judge_reason)}</span>` : ""}${p.why ? `<span class="pill bad">${esc(p.why)}</span>` : ""}
            ${p.answer_id && !state.demo ? `<span class="faint">audit #${esc(p.answer_id)}</span>` : ""}</div></div></div></div>`).join("") || '<p class="muted">Nothing matches.</p>';
  };
  $("#filters", page).addEventListener("click", (e) => { const b = e.target.closest("[data-c]"); if (b) { cat = b.dataset.c; draw(); } });
  $("#tricks", page).addEventListener("click", (e) => { const b = e.target.closest("[data-cat]"); if (b) { cat = b.dataset.cat; draw(); $("#probes", page).scrollIntoView({ behavior: "smooth", block: "start" }); } });
  $("#fails", page).addEventListener("change", (e) => { failsOnly = e.target.checked; draw(); });
  draw();
}
