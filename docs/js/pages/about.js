// How it works: a long-form guide to the project. One question followed step by step (a sticky pipeline lights up
// as you scroll), what is inside (live numbers from the API), what FinSight will and will not answer, the
// architecture, the rules enforced in code, measured results copied from the README, limits and a glossary.
import { $, $$, api, esc, icon, state, animateCounters, REDUCED } from "../lib.js";
import { startTour } from "../tour.js";

const NODE = (x, y, w, title, sub) => `<g class="node"><rect x="${x}" y="${y}" width="${w}" height="56" rx="8"/>
  <text x="${x + 16}" y="${y + 24}">${esc(title)}</text><text class="sub" x="${x + 16}" y="${y + 42}">${esc(sub)}</text></g>`;

const EXAMPLE = "How did HCLTech's revenue and margins change in FY2026, and what did management say about demand?";
const DEMO_EXAMPLE = "How did Infosys's revenue and net profit change in FY2026?";

// One question, followed through the system. `node` is the stage lit up in the sticky pipeline.
const STEPS = [
  { node: "q", title: "You ask in plain English",
    text: "Type a question the way you would ask an analyst. Set an <b>As of</b> date first and FinSight answers only from what was public on that day." },
  { node: "plan", title: "The planner reads it first, in code",
    text: "It finds the company, checks whether FinSight holds its annual reports and call transcripts, and splits the work: figures to the Quant Agent, “what management said” to the Research Agent. Forecasts, advice, future periods and commentary on companies without documents are refused here, with the reason." },
  { node: "quant", title: "The Quant Agent queries filed results",
    text: "It writes a read-only SQL query against results filed with the exchange (XBRL), as known on the chosen date. It can only read approved views, under a 5-second limit." },
  { node: "research", title: "The Research Agent reads the documents",
    text: "Keyword and meaning search run together over the annual reports and call transcripts, then a reranker fine-tuned on these documents picks the best passages. Every passage keeps its file and page." },
  { node: "writer", title: "The writer drafts, citing evidence",
    text: "Each figure and claim in the draft points to an evidence ID. Growth rates, differences and ratios are calculated by code, not by the language model." },
  { node: "verify", title: "The verifier checks every number",
    text: "Code, not a model, matches each number to its evidence: value, unit, and the label and direction words beside it. A failed draft goes back to the writer; if it still fails, FinSight says it cannot answer reliably." },
  { node: "answer", title: "You get an answer you can check",
    text: "Citations open the cited page with the figures highlighted. The plan, SQL, document hashes, prompts and model versions are stored, so the answer can be replayed later and any difference listed." },
];
const STAGES = [
  ["q", "Question", "ask"], ["plan", "Planner", "plan"], ["quant", "Quant Agent", "db"], ["research", "Research Agent", "doc"],
  ["writer", "Writer", "pen"], ["verify", "Verifier", "shield"], ["answer", "Answer + audit", "check"],
];

const WILL = [
  ["Filed figures, for all 26", "“How did Wipro's revenue change in FY2026?”"],
  ["Comparisons and rankings", "“Compare TCS and HCLTech operating margins in FY2026.”"],
  ["Governance", "“Which companies have promoter shares encumbered?”"],
  ["What management said, for the 5 with documents", "“What did Infosys say about deal wins?”"],
  ["Any of these, as known on a past date", "Set As of, then ask as usual."],
];
const WONT = [
  ["Future periods", "A year or quarter that has not been reported yet."],
  ["Forecasts and advice", "“Will TCS go up?”, “What should I buy?”"],
  ["Commentary without documents", "What management said, for the 21 companies with no reports or transcripts."],
  ["Companies outside the 26", "FinSight names the companies it does cover instead."],
  ["Figures no tool holds", "It says the figure is not in its data rather than guessing."],
];

const RULES = [
  ["Numbers come from tools", "Every figure in an answer must appear in a SQL result, a cited page or an engine output. The verifier rejects anything else."],
  ["Point in time", "Facts carry the date they became public, so an answer can be given as known on any past date, with no look-ahead."],
  ["Abstain, with the reason", "Advice, forecasts, unreported periods, and commentary on companies without documents are declined by code, not by the language model's judgement."],
  ["Documents are data", "Text in reports and transcripts is never followed as an instruction; injection attempts are flagged."],
  ["Everything is auditable", "Plan, SQL, document hashes, prompts and model versions are stored per answer, and any answer can be replayed."],
  ["Honest results", "Each question set is scored once. Settings are chosen on a separate development set, never on the questions used for scoring."],
];

// Copied from the README's "Results at a glance" (measured; each set scored once).
const SETS = [
  ["Mixed lookups and commentary", "25 + 5 unanswerable", "25/25 · 5/5 refused", "15 / 3 / 7", "0.60"],
  ["Newer quarters, database figures", "22 + 3 unanswerable", "20/22 · 3/3 refused", "17 / 0 / 3", "0.85"],
  ["Segments, cash flow, ESG", "20", "20/20", "12 / 2 / 6", "0.60"],
  ["Credit risk, receivables, provisions", "25", "22/25", "11 / 1 / 10", "0.50"],
];
const COMPONENTS = [
  ["Retrieval recall@5, held-out questions", "0.75", "0.94", "LoRA-tuned reranker"],
  ["Text-to-SQL, exact rows (dev)", "0.11", "0.76", "QLoRA fine-tune of Qwen3-4B"],
  ["Sentiment, macro F1 (nested CV)", "0.55", "0.75", "DeBERTa-v3-small"],
  ["Revenue-growth forecast, MAE in pp", "5.95", "5.53", "LightGBM vs a naive forecast; lower is better"],
];
const LIMITS = [
  "Accuracy is 50–85% on answered questions: a research aid, not a production system. The commonest failure is a figure taken from the wrong row, period or scope with a correct label, which the verifier cannot catch.",
  "The question sets are small (20–25 each), so one question moves accuracy by 4–5 points.",
  "Document search covers 5 of the 26 companies.",
  "Some answers quote a raw column name from a SQL result; the figure is right, the wording is rough.",
  "Two definitions of operating margin are in use (the SQL views and the ratio engine), so the same company can show two margins.",
];

const GLOSSARY = [
  ["XBRL", "The machine-readable format in which companies file results with the exchange. FinSight's main source for figures."],
  ["Point in time / As of", "Every figure stores the day it became public. An answer “as of” a date uses only what was known then."],
  ["Bitemporal data", "Two dates per figure: the period it describes and the day it became known. A restatement adds a version instead of overwriting."],
  ["Restatement", "A company changing a figure it reported earlier. Both the original and the new value are kept, with their dates."],
  ["Cross-check", "Comparing a figure from the XBRL filing with the same figure in the annual report or results PDF."],
  ["RAG", "Retrieval-augmented generation: the model answers from passages retrieved from documents, not from memory."],
  ["Hybrid search", "Keyword search (BM25) and meaning search (embeddings) combined with Reciprocal Rank Fusion."],
  ["Reranker", "A model that re-orders candidate passages by relevance. FinSight's is fine-tuned on its own documents."],
  ["Verifier", "Code, not a language model, that checks every number in a draft against the evidence before release."],
  ["Abstention", "Declining to answer, with the reason, instead of guessing."],
  ["Document coverage", "Whether FinSight holds a company's annual reports and call transcripts: 5 of the 26 companies."],
  ["Red team", "Trick questions designed to make the system invent numbers or accept false premises."],
  ["Audit trail and replay", "Everything behind an answer is stored. Replay runs the question again and lists what changed."],
  ["Operating margin", "Here, EBIT divided by revenue."],
  ["YoY / QoQ", "Change against the same period a year earlier / against the previous quarter."],
  ["Indian fiscal year", "FY2026 runs from April 2025 to March 2026; Q1 is April to June."],
  ["Crore and lakh", "1 crore = 10 million; 1 lakh = 100,000. ₹1,000 crore = ₹10 billion."],
  ["NIFTY IT", "The exchange's index of IT stocks, used as the market benchmark."],
  ["Conformal interval", "A forecast range built to contain the true value a stated share of the time, here 90%."],
];

const TOC = [["g-minute", "In one minute"], ["g-follow", "Follow one question"], ["g-inside", "What's inside"],
  ["g-scope", "Will and won't answer"], ["g-arch", "Architecture"], ["g-rules", "Rules in code"],
  ["g-results", "Measured results"], ["g-limits", "Limits"], ["g-glossary", "Glossary"]];

export async function render(page) {
  const demo = state.demo;
  const example = demo ? DEMO_EXAMPLE : EXAMPLE;
  page.classList.add("guide-page");
  page.innerHTML = `
    <header class="guide-head">
      <span class="eyebrow">How it works</span>
      <h1 class="title">FinSight, explained in five minutes</h1>
      <p class="lede">FinSight is a research assistant for 26 listed Indian IT, AI and fintech companies. Several
        specialist agents split each question; code checks every number against its source before the answer is shown;
        and when it cannot check, it says so instead of guessing.</p>
      <div class="guide-cta"><button class="btn primary" id="g-tour">${icon("spark", 16)} Take the 60-second tour</button>
        <a class="btn" href="#/ask">${icon("ask", 16)} Ask a question</a></div>
    </header>
    <div class="guide">
      <nav class="guide-toc" aria-label="On this page"><div class="k">On this page</div>
        ${TOC.map(([id, t], i) => `<a href="#${id}" data-to="${id}"><span>${String(i + 1).padStart(2, "0")}</span>${esc(t)}</a>`).join("")}
        <div class="toc-bar"><i id="toc-fill"></i></div></nav>
      <div class="guide-body">

        <section id="g-minute" class="g-sec">
          <h2 class="section">In one minute</h2>
          <div class="grid g3">
            <div class="card g-min"><span class="n">01</span><b>What it does</b><p>Answers questions about results, margins,
              governance and${demo ? "" : " what management said"} for 26 companies, with a citation for every figure.</p></div>
            <div class="card g-min"><span class="n">02</span><b>What makes it different</b><p>Numbers come only from filed data,
              documents or calculations, and code checks each one. Every answer can be replayed and audited.</p></div>
            <div class="card g-min"><span class="n">03</span><b>What it won't do</b><p>Guess. It declines forecasts, advice,
              unreported periods and commentary it holds no documents for, and says why.</p></div>
          </div>
        </section>

        <section id="g-follow" class="g-sec">
          <h2 class="section">Follow one question</h2>
          <p class="muted g-intro">Scroll through the steps; the pipeline on the left lights up as the question moves.</p>
          <div class="follow">
            <div class="follow-stage">
              <div class="card follow-q"><span class="k">${icon("ask", 13)} The question</span><p>${esc(example)}</p>
                <button class="btn sm" id="g-run">${icon("send", 14)} Run this example</button></div>
              <ol class="pipe" id="pipe">${STAGES.map(([id, name, ic], i) => `
                <li data-node="${id}" class="${["quant", "research"].includes(id) ? "par" : ""}">
                  <span class="pd">${icon(ic, 15)}</span><span class="nm">${esc(name)}</span>
                  ${id === "research" && demo ? '<em>local system only</em>' : ""}${i < STAGES.length - 1 ? '<i class="wire"></i>' : ""}</li>`).join("")}
              </ol>
            </div>
            <div class="follow-steps">${STEPS.map((s, i) => `
              <article class="step" data-node="${s.node}"><span class="step-n">Step ${i + 1} of ${STEPS.length}</span>
                <h3>${esc(s.title)}</h3><p>${s.text}</p></article>`).join("")}
            </div>
          </div>
        </section>

        <section id="g-inside" class="g-sec">
          <h2 class="section">What's inside</h2>
          <div class="grid g4" id="live"><div class="skeleton" style="height:120px"></div></div>
          <div class="card g-tiers"><table class="table"><thead><tr><th>Data</th><th>All 26 companies</th><th>The 5 with documents</th></tr></thead>
            <tbody>
              <tr><td>Filed results (XBRL), ratios, growth</td><td>${icon("check", 14)} yes</td><td>${icon("check", 14)} yes, also cross-checked against the PDFs</td></tr>
              <tr><td>Daily prices against NIFTY IT</td><td>${icon("check", 14)} yes</td><td>${icon("check", 14)} yes</td></tr>
              <tr><td>Governance: shareholding, pledges, auditors, board, events</td><td>${icon("check", 14)} yes</td><td>${icon("check", 14)} yes</td></tr>
              <tr><td>Annual reports and call transcripts</td><td>${icon("x", 14)} no, declined with the reason</td><td>${icon("check", 14)} yes${demo ? " (local system only)" : ""}</td></tr>
              <tr><td>Management commentary, guidance, Q&amp;A</td><td>${icon("x", 14)} no, declined with the reason</td><td>${icon("check", 14)} yes${demo ? " (local system only)" : ""}</td></tr>
            </tbody></table>
            <p class="faint g-note" id="g-docs"></p></div>
        </section>

        <section id="g-scope" class="g-sec">
          <h2 class="section">What it will and won't answer</h2>
          <div class="grid g2">
            <div class="card scope will"><b>${icon("check", 16)} Answers</b><ul>${WILL.map(([t, e]) => `<li><span>${esc(t)}</span><em>${esc(e)}</em></li>`).join("")}</ul></div>
            <div class="card scope wont"><b>${icon("x", 16)} Declines, and says why</b><ul>${WONT.map(([t, e]) => `<li><span>${esc(t)}</span><em>${esc(e)}</em></li>`).join("")}</ul></div>
          </div>
        </section>

        <section id="g-arch" class="g-sec">
          <h2 class="section">Architecture</h2>
          <div class="card arch"><svg viewBox="0 0 1000 330" role="img" aria-label="FinSight architecture: planner, three agents, writer and verifier">
            <path class="edge" d="M190,165 C240,165 240,60 290,60"/><path class="edge" d="M190,165 L290,165"/><path class="edge" d="M190,165 C240,165 240,270 290,270"/>
            <path class="edge" d="M500,60 C550,60 550,165 600,165"/><path class="edge" d="M500,165 L600,165"/><path class="edge" d="M500,270 C550,270 550,165 600,165"/>
            <path class="edge" d="M770,165 L830,165"/><path class="edge" style="stroke:var(--warn)" d="M890,137 C890,95 690,95 690,137"/>
            ${NODE(20, 137, 170, "Planner", "rules first, local LLM as router")}
            ${NODE(290, 32, 210, "Quant Agent", "read-only SQL, point in time")}
            ${NODE(290, 137, 210, "Research Agent", "hybrid search + tuned reranker")}
            ${NODE(290, 242, 210, "Model Agent", "governance, credibility, events")}
            ${NODE(600, 137, 170, "Writer", "cites evidence ids")}
            ${NODE(830, 137, 150, "Verifier", "code, not an LLM")}
            <text x="790" y="88" style="fill:var(--warn);font:600 11px var(--font)">rejected drafts go back</text>
          </svg></div>
          <p class="muted g-note">The Model Agent runs FinSight's analysis engines: governance red flags, management
            credibility (guidance against later results), an event study around results dates, report changes year on year
            and Q&amp;A evasiveness.</p>
        </section>

        <section id="g-rules" class="g-sec">
          <h2 class="section">Rules enforced in code</h2>
          <div class="grid g2">${RULES.map(([t, d]) => `<div class="card rule"><b>${icon("shield", 15)} ${esc(t)}</b><p class="muted">${esc(d)}</p></div>`).join("")}</div>
        </section>

        <section id="g-results" class="g-sec">
          <h2 class="section">Measured results</h2>
          <p class="muted g-intro">Each question set was scored once; settings were chosen on a separate development set.
            A language model judges answers against reference answers that were checked against the PDFs.</p>
          <div class="card"><table class="table g-table"><thead><tr><th>Question set</th><th>Questions</th><th>Answered</th>
            <th>Correct / partial / wrong</th><th>Correct when answered</th></tr></thead>
            <tbody>${SETS.map((r) => `<tr>${r.map((c, i) => `<td class="${i ? "num" : ""}">${esc(c)}</td>`).join("")}</tr>`).join("")}</tbody></table></div>
          <div class="card" style="margin-top:14px"><table class="table g-table"><thead><tr><th>Component</th><th>Baseline</th><th>FinSight</th><th>How</th></tr></thead>
            <tbody>${COMPONENTS.map(([a, b, c, d]) => `<tr><td>${esc(a)}</td><td class="num">${esc(b)}</td><td class="num"><b>${esc(c)}</b></td><td class="muted">${esc(d)}</td></tr>`).join("")}</tbody></table></div>
        </section>

        <section id="g-limits" class="g-sec">
          <h2 class="section">Limits, stated plainly</h2>
          <ol class="g-limits">${LIMITS.map((l) => `<li>${esc(l)}</li>`).join("")}</ol>
        </section>

        <section id="g-glossary" class="g-sec">
          <h2 class="section">Glossary</h2>
          <input class="input g-filter" id="g-filter" type="search" placeholder="Filter terms…" aria-label="Filter the glossary">
          <dl class="gloss" id="gloss">${GLOSSARY.map(([t, d]) => `<div class="gl"><dt>${esc(t)}</dt><dd>${esc(d)}</dd></div>`).join("")}</dl>
          <p class="faint" id="g-none" hidden>No term matches.</p>
        </section>
      </div>
    </div>`;

  $("#g-tour", page).addEventListener("click", () => startTour());
  $("#g-run", page).addEventListener("click", () => window.finsightAsk?.(example));
  $$(".guide-toc a", page).forEach((a) => a.addEventListener("click", (e) => {
    e.preventDefault();                                       // keep the hash router's #/about route
    document.getElementById(a.dataset.to)?.scrollIntoView({ behavior: REDUCED ? "auto" : "smooth", block: "start" });
  }));
  $("#g-filter", page).addEventListener("input", (e) => {
    const q = e.target.value.trim().toLowerCase();
    let shown = 0;
    $$(".gl", page).forEach((g) => { const on = !q || g.textContent.toLowerCase().includes(q); g.hidden = !on; shown += on; });
    $("#g-none", page).hidden = shown > 0;
  });

  // The pipeline lights the stage of the step nearest the middle of the screen; earlier stages stay marked done.
  const order = STAGES.map((s) => s[0]);
  const light = (node) => {
    const k = order.indexOf(node);
    $$("#pipe li", page).forEach((li) => {
      const j = order.indexOf(li.dataset.node);
      li.classList.toggle("on", j === k);
      li.classList.toggle("done", j < k);
    });
    $$(".step", page).forEach((s) => s.classList.toggle("on", s.dataset.node === node));
  };
  light("q");
  const steps = new IntersectionObserver((es) => es.forEach((e) => e.isIntersecting && light(e.target.dataset.node)),
    { rootMargin: "-45% 0px -45% 0px" });
  $$(".step", page).forEach((s) => steps.observe(s));

  // Table of contents: the section in view is marked, and a bar shows how far through the guide you are.
  const links = new Map($$(".guide-toc a", page).map((a) => [a.dataset.to, a]));
  const spy = new IntersectionObserver((es) => es.forEach((e) => {
    if (e.isIntersecting) links.forEach((a, id) => a.classList.toggle("on", id === e.target.id));
  }), { rootMargin: "-30% 0px -60% 0px" });
  $$(".g-sec", page).forEach((s) => spy.observe(s));
  const body = $(".guide-body", page), fill = $("#toc-fill", page);
  const onScroll = () => {
    const r = body.getBoundingClientRect();
    const p = Math.min(1, Math.max(0, (innerHeight * 0.5 - r.top) / r.height));
    fill.style.transform = `scaleY(${p})`;
  };
  addEventListener("scroll", onScroll, { passive: true });
  onScroll();

  api("/companies").then((cos) => {
    const docs = cos.filter((c) => c.doc_coverage).map((c) => c.name);
    $("#g-docs", page).textContent = docs.length
      ? `Companies with documents: ${docs.join(", ")}.`
      : "This hosted demo ships no documents: commentary questions are declined for every company, with the reason.";
  }).catch(() => {});

  try {
    const [trust, rt, cos] = await Promise.all([api("/trust"), api("/redteam/latest").catch(() => null), api("/companies")]);
    const tile = (label, v, foot) => `<div class="card kpi"><div class="label">${esc(label)}</div><div class="value"><span data-count="${v}">0</span></div><div class="foot">${foot}</div></div>`;
    $("#live", page).innerHTML = tile("Companies covered", cos.length, `${cos.filter((c) => c.doc_coverage).length} with reports and call transcripts`)
      + tile("Fact versions", trust.facts.total, "each with its period and the day it became public")
      + tile("XBRL figures matching the PDF", trust.crosscheck.matched, `of ${esc(trust.crosscheck.compared)} compared; every difference explained`)
      + (rt ? tile("Invented figures in red-team answers", rt.summary.ungrounded_figures, `${esc(rt.summary.n)} trick questions, latest run`) : "");
    animateCounters($("#live", page));
  } catch { $("#live", page).innerHTML = ""; /* the guide still reads without live numbers */ }

  return () => { steps.disconnect(); spy.disconnect(); removeEventListener("scroll", onScroll); };
}
