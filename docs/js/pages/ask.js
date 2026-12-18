// Ask: the question composer, the live agent pipeline (driven by the server-sent events of /ask/stream), and the
// verified answer with figure marks, citation chips and a source drawer that shows the cited page highlighted.
import {
  $, $$, esc, h, icon, state, toast, REASONS, REDUCED, renderAnswer, citedFigures, parseCitation, docName,
  openDrawer, showPage, API_BASE,
} from "../lib.js";
import { resultsFeed } from "../market.js";

const EXAMPLES = [
  { q: "How did HCLTech's revenue and margins change in FY2026, and what did management say about demand?", tag: "Financials + call" },
  { q: "What were TCS's related-party transactions with the Tata Sons group in FY2026?", tag: "Annual report" },
  { q: "Compare Infosys and Persistent Systems operating margins in FY2026.", tag: "Peer comparison" },
  { q: "Which companies have promoter shares encumbered?", tag: "Governance" },
  { q: "What did Wipro's management say about deal wins?", tag: "Expect a refusal: no documents" },
  { q: "Should I buy Paytm shares now?", tag: "Expect a refusal: advice" },
];
// The hosted demo ships figures, prices and governance only (no annual reports or call transcripts).
const DEMO_EXAMPLES = [
  { q: "How did Infosys's revenue and net profit change in FY2026?", tag: "Financials" },
  { q: "Compare TCS and HCLTech operating margins in FY2026.", tag: "Peer comparison" },
  { q: "How much of Mphasis's promoter stake is encumbered?", tag: "Governance" },
  { q: "Which companies have promoter shares encumbered?", tag: "Governance" },
  { q: "What did Wipro's management say about deal wins?", tag: "Expect a refusal: no documents in the demo" },
  { q: "Should I buy Paytm shares now?", tag: "Expect a refusal: advice" },
];

// ------------------------------------------------------------------------------------------------- pipeline --
const NODES = [
  { id: "planner", label: "Planner", icon: "plan", x: 20, y: 75 },
  { id: "quant", label: "Quant · SQL", icon: "db", x: 250, y: 15 },
  { id: "research", label: "Research · RAG", icon: "doc", x: 250, y: 75 },
  { id: "model", label: "Model · engines", icon: "cpu", x: 250, y: 135 },
  { id: "writer", label: "Writer", icon: "pen", x: 480, y: 75 },
  { id: "verifier", label: "Verifier", icon: "shield", x: 670, y: 75 },
  { id: "answer", label: "Answer", icon: "check", x: 850, y: 75, w: 110 },
];
const EDGES = {
  "planner-quant": "M150,95 C200,95 200,35 250,35",
  "planner-research": "M150,95 L250,95",
  "planner-model": "M150,95 C200,95 200,155 250,155",
  "quant-writer": "M380,35 C430,35 430,95 480,95",
  "research-writer": "M380,95 L480,95",
  "model-writer": "M380,155 C430,155 430,95 480,95",
  "writer-verifier": "M610,95 L670,95",
  "verifier-answer": "M800,95 L850,95",
  "retry": "M735,75 C735,18 545,18 545,75",
};
const ICONS = {
  plan: '<path d="M4 6h16M4 12h10M4 18h6"/><circle cx="18" cy="16" r="3"/>',
  db: '<ellipse cx="12" cy="5.5" rx="8" ry="2.5"/><path d="M4 5.5v13c0 1.4 3.6 2.5 8 2.5s8-1.1 8-2.5v-13M4 12c0 1.4 3.6 2.5 8 2.5s8-1.1 8-2.5"/>',
  doc: '<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8l-5-5z"/><path d="M14 3v5h5"/>',
  cpu: '<rect x="6" y="6" width="12" height="12" rx="2"/><path d="M9 2v4M15 2v4M9 18v4M15 18v4M2 9h4M2 15h4M18 9h4M18 15h4"/>',
  pen: '<path d="M4 20l4-1 11-11-3-3L5 16l-1 4z"/>',
  shield: '<path d="M12 3l8 3v6c0 4.5-3.4 8.3-8 9-4.6-.7-8-4.5-8-9V6l8-3z"/>',
  check: '<path d="M5 12.5l4.5 4.5L19 7.5"/>',
};
function pipelineSvg() {
  const edges = Object.entries(EDGES).map(([k, d]) =>
    `<path class="pl-edge" data-e="${k}" d="${d}" ${k === "retry" ? 'marker-end="url(#arr)" style="opacity:0"' : ""}/>`).join("");
  const nodes = NODES.map((n) => {
    const w = n.w || 130;
    return `<g class="pl-node" data-n="${n.id}">
      <rect class="halo" x="${n.x}" y="${n.y}" width="${w}" height="40" rx="8"/>
      <rect x="${n.x}" y="${n.y}" width="${w}" height="40" rx="8"/>
      <svg x="${n.x + 14}" y="${n.y + 11}" width="18" height="18" viewBox="0 0 24 24"><g class="ic">${ICONS[n.icon]}</g></svg>
      <text x="${n.x + 40}" y="${n.y + 25}">${esc(n.label)}</text></g>`;
  }).join("");
  return `<svg viewBox="0 0 980 190" role="img" aria-label="Agent pipeline">
    <defs><marker id="arr" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="var(--warn)"/></marker></defs>
    ${edges}${nodes}</svg>`;
}

class Pipeline {
  constructor(root) {
    this.root = root;
    this.pending = {};
    this.n("planner", "active");
  }
  n(id, cls) {
    const g = this.root.querySelector(`[data-n="${id}"]`);
    if (!g) return;
    g.classList.remove("active", "done", "bad", "warn", "off");
    if (cls) g.classList.add(cls);
  }
  e(id, cls) {
    const p = this.root.querySelector(`[data-e="${id}"]`);
    if (!p) return;
    p.classList.remove("flow", "done", "retry", "off");
    if (cls) p.classList.add(cls);
    if (id === "retry") p.style.opacity = cls ? 1 : 0;
  }
  on(ev) {
    const agents = ["quant", "research", "model"];
    if (ev.event === "plan") {
      this.n("planner", "done");
      const used = {};
      (ev.tasks || []).forEach((t) => { used[t.agent] = (used[t.agent] || 0) + 1; });
      this.pending = used;
      agents.forEach((a) => {
        if (used[a]) { this.n(a, "active"); this.e(`planner-${a}`, "flow"); }
        else { this.n(a, "off"); this.e(`planner-${a}`, "off"); this.e(`${a}-writer`, "off"); }
      });
      if (ev.refusal || !Object.keys(used).length) {
        if (ev.refusal) { ["writer", "verifier"].forEach((x) => this.n(x, "off")); this.e("writer-verifier", "off"); this.e("verifier-answer", "off"); }
        else this.n("writer", "active");
      }
    } else if (ev.event === "tool") {
      const a = ev.agent;
      this.pending[a] = (this.pending[a] || 1) - 1;
      if (this.pending[a] <= 0) {
        this.n(a, ev.ok ? "done" : "bad");
        this.e(`planner-${a}`, "done");
        this.e(`${a}-writer`, "flow");
      }
      if (Object.values(this.pending).every((v) => v <= 0)) this.n("writer", "active");
    } else if (ev.event === "draft") {
      agents.forEach((a) => { const p = this.root.querySelector(`[data-e="${a}-writer"]`); if (p?.classList.contains("flow")) this.e(`${a}-writer`, "done"); });
      this.e("retry", null);
      this.n("writer", ev.answerable ? "done" : "warn");
      this.e("writer-verifier", "flow");
      this.n("verifier", "active");
    } else if (ev.event === "verdict") {
      if (ev.ok) {
        this.n("verifier", "done"); this.e("writer-verifier", "done"); this.e("verifier-answer", "flow"); this.n("answer", "active");
      } else {
        this.n("verifier", "bad"); this.e("retry", "retry"); this.n("writer", "active"); this.e("writer-verifier", null);
      }
    } else if (ev.event === "final") {
      $$(".pl-edge.flow", this.root).forEach((p) => { p.classList.remove("flow"); p.classList.add("done"); });
      this.e("retry", null);
      const st = ev.answer.status;
      this.n("answer", st === "refused" ? "warn" : "done");
      if (st !== "refused") this.e("verifier-answer", "done");
      $$(".pl-node.active", this.root).forEach((g) => { g.classList.remove("active"); g.classList.add("done"); });
    } else if (ev.event === "error" || ev.event === "writer_failed") {
      $$(".pl-node.active", this.root).forEach((g) => { g.classList.remove("active"); g.classList.add("bad"); });
      $$(".pl-edge.flow", this.root).forEach((p) => p.classList.remove("flow"));
    }
  }
}

// --------------------------------------------------------------------------------------------- event lines --
function eventLine(e) {
  const k = e.event;
  if (k === "plan") {
    const who = (e.symbols || []).join(", ") || e.segment || "no company named";
    const tasks = (e.tasks || []).map((t) => `${t.agent}/${t.tool}`).join(", ") || "none";
    let s = `<b>Planner</b> · companies: ${esc(who)} · tasks: ${esc(tasks)}`;
    if (e.not_covered?.length) s += ` · <span class="faint">no documents for ${esc(e.not_covered.join(", "))}</span>`;
    if (e.refusal) s += `<br><span style="color:var(--warn)">declined before any tool ran: ${esc(REASONS[e.refusal] || e.refusal)}</span>`;
    return s;
  }
  if (k === "tool") {
    return `${e.ok ? "✓" : "✗"} <b>${esc(e.agent)} / ${esc(e.tool)}</b> · ${Number(e.seconds).toFixed(1)} s · evidence ${esc((e.evidence_ids || []).join(", ") || "none")}${e.error ? ` · <span style="color:var(--bad)">${esc(e.error)}</span>` : ""}`;
  }
  if (k === "draft") return `<b>Writer</b> · draft ${esc(e.attempt)} (${esc(e.model)})${e.answerable ? "" : " · declines to answer"}`;
  if (k === "verdict") {
    if (e.ok) return `<b>Verifier</b> · draft ${esc(e.attempt)} accepted: every figure is in the evidence it cites`;
    return `<b>Verifier</b> · draft ${esc(e.attempt)} rejected, sent back to the Writer<ul>${(e.problems || []).slice(0, 5).map((p) => `<li>${esc(p)}</li>`).join("")}</ul>`;
  }
  if (k === "writer_failed") return "<b>Writer</b> · no writer model was available";
  if (k === "error") return `<span style="color:var(--bad)"><b>Error</b> · ${esc(e.message)}</span>`;
  return esc(JSON.stringify(e));
}

// -------------------------------------------------------------------------------------------------- answer --
function answerCard(a, turn) {
  const refused = a.status === "refused";
  const figs = citedFigures(a.text);
  const badge = refused
    ? `<span class="verified warn">${icon("alert", 16)} Declined</span>`
    : a.status === "partial"
      ? `<span class="verified warn">${icon("check", 16)} Partly answered</span>`
      : `<span class="verified"><svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg>Verified · every figure checked</span>`;
  const abst = (a.abstentions || []).map((x) => `<div class="pill warn" style="white-space:normal;margin:0 0 10px">${icon("alert", 14)} ${esc(x.text)}</div>`).join("");
  const reason = refused ? `<p style="margin-top:0"><b>FinSight does not answer this</b>, because ${esc(REASONS[a.refusal_reason] || "of its rules")}.</p>` : "";
  const sources = (a.sources || []).map((s) => {
    const c = parseCitation(s.citation);
    const sub = c ? docName(s.citation) : s.sql ? "Database query · read-only, point in time" : s.tool;
    return `<button class="source" data-src="${esc(s.id)}"><span class="tag">${esc(s.id)}</span>
      <span><div class="s-t">${icon(s.kind === "document" ? "doc" : s.kind === "numbers" ? "db" : "cpu", 14)} ${esc(s.label)}</div><div class="s-s">${esc(sub)}</div></span></button>`;
  }).join("");
  const el = h(`<div class="card answer ${refused ? "refused" : ""}">
    <div class="answer-head">${badge}${state.asOf || turn.asOf ? `<span class="pill warn">${icon("clock", 13)} as known on ${esc(turn.asOf || state.asOf)}</span>` : ""}
      <span class="spacer" style="flex:1"></span><span class="faint num" style="font-size:12.5px">${Number(a.seconds).toFixed(1)} s · ${esc(a.attempts)} draft${a.attempts === 1 ? "" : "s"}</span></div>
    ${abst}${reason}
    <div class="answer-body">${renderAnswer(a.text, a.sources, { words: !turn.shown })}</div>
    ${sources ? `<div class="card-title" style="margin:18px 0 8px">${icon("search", 15)} Sources · click one to check it</div><div class="sources">${sources}</div>` : ""}
    <div class="answer-foot"><span>answer #${esc(a.answer_id)}</span>${a.problems?.length ? `<span class="pill warn">${a.problems.length} Verifier objection${a.problems.length === 1 ? "" : "s"} fixed on the way</span>` : ""}
      <span class="grow"></span>
      <button class="btn" data-act="copy">${icon("copy", 15)} Copy</button>
      ${a.answer_id ? `<button class="btn" data-act="replay" title="Run it again and report what changed">${icon("replay", 15)} Replay</button>` : ""}</div>
  </div>`);
  turn.shown = true;
  const bySource = Object.fromEntries((a.sources || []).map((s) => [s.id, s]));
  const open = (id) => {
    const s = bySource[id];
    if (!s) return;
    const c = parseCitation(s.citation);
    if (c && c.page) {
      showPage(c.path, c.page, figs[id] || [], `${s.id} · ${docName(s.citation)}`);
      const body = $("#drawer-body");
      body.append(h(`<details class="acc"><summary>${icon("doc", 16)} The passage FinSight read<span class="chev">${icon("arrow", 16)}</span></summary><div class="acc-body"><pre class="code">${esc(s.text)}</pre></div></details>`));
    } else {
      openDrawer(`${icon(s.kind === "numbers" ? "db" : "cpu", 18)} ${esc(s.id)} · ${esc(s.label)}`,
        `${s.sql ? `<div class="card-title">Read-only SQL, run on the point-in-time views</div><pre class="code">${esc(s.sql)}</pre>` : ""}
         <div class="card-title" style="margin-top:16px">What the tool returned</div><pre class="code">${esc(s.text)}</pre>
         ${figs[id]?.length ? `<p class="muted">Figures the answer takes from ${esc(id)}: ${figs[id].map((v) => `<b class="num">${esc(v)}</b>`).join(", ")}</p>` : ""}`);
    }
  };
  el.addEventListener("click", async (e) => {
    const cite = e.target.closest("[data-cite]"), src = e.target.closest("[data-src]"), act = e.target.closest("[data-act]");
    if (cite) open(cite.dataset.cite);
    if (src) open(src.dataset.src);
    if (act?.dataset.act === "copy") {
      await navigator.clipboard?.writeText(a.text);
      toast("Answer copied");
    }
    if (act?.dataset.act === "replay") {
      act.disabled = true;
      act.innerHTML = `<span class="spinner"></span> Replaying…`;
      try {
        const r = await fetch(`${API_BASE}/answers/${a.answer_id}/replay`, { method: "POST" }).then((x) => x.json());
        if (r.identical) toast(`Replay #${esc(r.replay_id)} reproduced answer #${esc(a.answer_id)} exactly.`, "good", 6000);
        else toast(`Replay #${esc(r.replay_id)} differs:<br>${(r.differences || []).map((d) => `· ${esc(d)}`).join("<br>")}`, "warn", 9000);
      } catch (err) { toast(`Replay failed: ${esc(err.message)}`, "bad"); }
      act.disabled = false;
      act.innerHTML = `${icon("replay", 15)} Replay`;
    }
  });
  return el;
}

// ---------------------------------------------------------------------------------------------------- turn --
function turnView(turn) {
  const el = h(`<div class="turn" style="display:flex;flex-direction:column;gap:14px">
    <div class="q-bubble">${esc(turn.question)}</div>
    ${turn.asOf ? `<div class="q-meta">${icon("clock", 12)} asked as known on ${esc(turn.asOf)}</div>` : ""}
    <div class="card glass pipeline">
      <div class="pl-head"><span class="status-ic"></span><b class="status-t">Working</b><span class="faint num timer"></span><span class="grow"></span>
        <button class="btn" data-toggle style="padding:5px 10px;font-size:12.5px">Steps</button></div>
      ${pipelineSvg()}
      <div class="events"></div>
    </div>
    <div class="answer-slot"></div></div>`);
  const pl = new Pipeline(el.querySelector(".pipeline svg").parentElement);
  const events = el.querySelector(".events");
  el.querySelector("[data-toggle]").addEventListener("click", () => events.classList.toggle("open"));
  const addEvent = (e) => {
    events.append(h(`<div class="ev"><span class="t">${e.t !== undefined ? Number(e.t).toFixed(1) + "s" : ""}</span><div>${eventLine(e)}</div></div>`));
    pl.on(e);
  };
  const finish = () => {
    const done = turn.final;
    el.querySelector(".status-ic").innerHTML = done
      ? (done.status === "refused" ? `<span style="color:var(--warn)">${icon("alert", 16)}</span>` : `<span style="color:var(--good)">${icon("check", 16)}</span>`)
      : `<span style="color:var(--bad)">${icon("x", 16)}</span>`;
    el.querySelector(".status-t").textContent = done ? (done.status === "refused" ? "Declined" : "Done") : "Stopped";
    el.querySelector(".timer").textContent = done ? `${Number(done.seconds).toFixed(1)} s` : "";
    events.classList.remove("open");
    if (done) el.querySelector(".answer-slot").replaceChildren(answerCard(done, turn));
  };
  return { el, addEvent, finish, pl };
}

function markRunning(view) {
  view.el.querySelector(".status-ic").innerHTML = '<span class="spinner"></span>';
  view.el.querySelector(".events").classList.add("open");
}
// turn.view is the turn's current on-screen view: leaving the page and coming back re-attaches a running question.
async function run(turn) {
  turn.running = true;
  markRunning(turn.view);
  const t0 = performance.now();
  const timer = setInterval(() => { turn.view.el.querySelector(".timer").textContent = `${((performance.now() - t0) / 1000).toFixed(1)} s`; }, 100);
  const params = new URLSearchParams({ question: turn.question, session_id: sessionId() });
  if (turn.asOf) params.set("as_of", turn.asOf);
  try {
    const resp = await fetch(`${API_BASE}/ask/stream?${params}`);
    if (!resp.ok) {
      let msg = resp.statusText;
      try { msg = (await resp.json()).detail || msg; } catch { /* not JSON */ }
      throw new Error(msg);
    }
    const reader = resp.body.getReader(), dec = new TextDecoder();
    let buf = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      let i;
      while ((i = buf.indexOf("\n")) >= 0) {
        const line = buf.slice(0, i).trim();
        buf = buf.slice(i + 1);
        if (!line.startsWith("data: ")) continue;
        const ev = JSON.parse(line.slice(6));
        if (ev.event === "final") { turn.final = ev.answer; turn.view.pl.on(ev); }
        else { turn.events.push(ev); turn.view.addEvent(ev); }
      }
    }
  } catch (err) {
    const ev = { event: "error", message: String(err.message || err) };
    turn.events.push(ev);
    turn.view.addEvent(ev);
    toast(esc(ev.message), "bad");
  } finally {
    clearInterval(timer);
    turn.running = false;
    turn.view.finish();
  }
}
function sessionId() {
  let s = sessionStorage.getItem("finsight-session");
  if (!s) { s = `web-${crypto.randomUUID().slice(0, 12)}`; sessionStorage.setItem("finsight-session", s); }
  return s;
}

// ---------------------------------------------------------------------------------------------------- page --
export async function render(page) {
  const hasTurns = state.turns.length > 0;
  const examples = state.demo ? DEMO_EXAMPLES : EXAMPLES;
  const lede = state.demo
    ? `Figures come from filed results in the database, checked against their source before the answer is shown.
        When a figure cannot be checked, the answer says so instead.`
    : `Figures come from filed results in the database; commentary comes from annual reports and
        earnings-call transcripts, cited to the page. Each figure is checked against its source before the answer is shown.
        When a figure cannot be checked, the answer says so instead.`;
  page.innerHTML = `
    ${hasTurns ? "" : `<section class="hero">
      <span class="eyebrow">Research assistant · 26 listed Indian IT, AI and fintech companies</span>
      <h1>Ask a question about the companies' financials, governance or disclosures</h1>
      <p class="lede">${lede}</p>
      ${state.demo ? `<div class="demo-note">${icon("about", 15)}<span><b>Hosted demo.</b> Financial figures, prices and
        governance data for all 26 companies. Search over annual reports and earnings-call transcripts runs only in the
        full local system, so questions about management commentary are declined here with the reason. At most 30
        questions an hour across all visitors.</span></div>` : ""}
    </section>`}
    <div class="thread" id="thread"></div>
    <div class="composer ${hasTurns ? "docked" : ""}" id="composer"><div class="composer-inner">
      <textarea id="q" rows="1" aria-label="Your question" placeholder=""></textarea>
      <button class="send" id="send" aria-label="Ask">${icon("send", 20)}</button></div></div>
    ${hasTurns ? "" : `<div class="suggest-label" id="suggest-label">Example questions</div>
    <div class="suggest stagger" id="suggest">${examples.map((x, i) =>
      `<button class="chip" style="--i:${i}" data-q="${esc(x.q)}"><span>${esc(x.q)}<span class="chip-tag ${x.tag.startsWith("Expect") ? "warn" : ""}">${esc(x.tag)}</span></span></button>`).join("")}</div>
    <div class="trust-strip">
      <span>${icon("db")}<span><b>Filed figures</b><br>Numbers come from exchange filings and the ratio engine, not from the language model.</span></span>
      <span>${icon("doc")}<span><b>Page citations</b><br>Each document claim opens the cited report page with the figures marked.</span></span>
      <span>${icon("shield")}<span><b>Checked or withheld</b><br>Unverifiable answers are declined with a reason, and every answer is stored for replay.</span></span>
    </div>
    <section class="results-feed" id="feed"></section>`}`;

  const thread = $("#thread", page), ta = $("#q", page), send = $("#send", page);
  for (const t of state.turns) {
    const v = turnView(t);
    thread.append(v.el);
    t.events.forEach((e) => v.addEvent(e));
    t.view = v;
    if (t.running) { markRunning(v); continue; }
    if (t.final) v.pl.on({ event: "final", answer: t.final });
    v.finish();
  }

  const composer = $("#composer", page), FOLLOW_UP = "Ask a follow-up, or about another company";
  const FIRST = "e.g. How did Infosys's operating margin change between FY2025 and FY2026?";
  ta.placeholder = hasTurns ? FOLLOW_UP : FIRST;
  const stopTyping = hasTurns ? () => {} : typewriter(ta, examples.map((x) => x.q), FIRST);
  if (!hasTurns) resultsFeed($("#feed", page));
  ta.addEventListener("input", () => { ta.style.height = "auto"; ta.style.height = `${Math.min(ta.scrollHeight, 160)}px`; });

  const ask = async (question) => {
    question = (question || "").trim();
    if (question.length < 3 || state.turns.some((t) => t.running)) {
      if (question.length >= 3) toast("FinSight answers one question at a time; the current one is still running.", "warn");
      return;
    }
    $(".hero", page)?.remove();
    $("#suggest", page)?.remove();
    $("#suggest-label", page)?.remove();
    $(".trust-strip", page)?.remove();
    $("#feed", page)?.remove();
    stopTyping();
    composer.classList.add("docked");
    ta.placeholder = FOLLOW_UP;
    ta.value = "";
    ta.style.height = "auto";
    const turn = { question, asOf: state.asOf, events: [], final: null };
    state.turns.push(turn);
    turn.view = turnView(turn);
    thread.append(turn.view.el);
    turn.view.el.scrollIntoView({ behavior: REDUCED ? "auto" : "smooth", block: "start" });
    send.disabled = true;
    await run(turn);
    send.disabled = false;
    if (document.body.contains(ta)) ta.focus();
  };
  send.addEventListener("click", () => ask(ta.value));
  ta.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); ask(ta.value); } });
  $("#suggest", page)?.addEventListener("click", (e) => { const b = e.target.closest("[data-q]"); if (b) ask(b.dataset.q); });
  const onExternal = (e) => { sessionStorage.removeItem("finsight-pending-q"); ask(e.detail); };
  window.addEventListener("finsight:ask", onExternal);
  const pending = sessionStorage.getItem("finsight-pending-q");
  if (pending) { sessionStorage.removeItem("finsight-pending-q"); setTimeout(() => ask(pending), 350); }
  if (hasTurns) setTimeout(() => thread.lastElementChild?.scrollIntoView({ block: "start" }), 60);

  return () => { stopTyping(); window.removeEventListener("finsight:ask", onExternal); };
}

// Types example questions into the empty box's placeholder, one after another; stops for good once the user acts.
function typewriter(ta, lines, fallback) {
  if (REDUCED || !lines.length) return () => {};
  let li = 0, ci = 0, dir = 1, timer = 0, stopped = false;
  const tick = () => {
    if (stopped) return;
    if (ta.value || document.activeElement === ta) { ta.placeholder = fallback; timer = setTimeout(tick, 1200); return; }
    const line = lines[li];
    ci += dir;
    ta.placeholder = line.slice(0, ci) + (dir > 0 ? "▍" : "");
    let wait = dir > 0 ? 28 + Math.random() * 40 : 12;
    if (dir > 0 && ci >= line.length) { dir = -1; wait = 2200; ta.placeholder = line; }
    else if (dir < 0 && ci <= 0) { dir = 1; li = (li + 1) % lines.length; wait = 400; }
    timer = setTimeout(tick, wait);
  };
  timer = setTimeout(tick, 900);
  return () => { stopped = true; clearTimeout(timer); ta.placeholder = ta.placeholder.replace("▍", ""); };
}
