// Overview: the landing page. A question box, NIFTY IT over the last year, top movers, breadth by segment, the latest
// results filed, the system's own quality record and how an answer is made. Every figure comes from the API
// (/market, /market/results, /trust, /redteam/latest), as known on the "As of" date; this file only draws.
import { $, $$, api, asOfParam, esc, icon, indian, state, SEG, countUp, showTip, hideTip, REDUCED } from "../lib.js";
import { marketData, resultsData, move, shortDate, WINDOWS, WINDOW_LABEL } from "../market.js";
import { waveField, skyline } from "../scene3d.js";
import { startTour, offerTour } from "../tour.js";
import { yearRace } from "../race.js";

const PAUSE = '<svg width="16" height="16" viewBox="0 0 24 24" fill="currentColor"><rect x="6" y="5" width="4" height="14" rx="1"/><rect x="14" y="5" width="4" height="14" rx="1"/></svg>';
const PLAY = '<svg width="16" height="16" viewBox="0 0 24 24" fill="currentColor"><path d="M7 5v14l12-7z"/></svg>';

const EXAMPLES = [
  "How did HCLTech's revenue and margins change in FY2026?",
  "What were TCS's related-party transactions with the Tata Sons group in FY2026?",
  "Compare Infosys and Persistent Systems operating margins in FY2026.",
  "Which companies have promoter shares encumbered?",
];
const DEMO_EXAMPLES = [
  "How did Infosys's revenue and net profit change in FY2026?",
  "Compare TCS and HCLTech operating margins in FY2026.",
  "How much of Mphasis's promoter stake is encumbered?",
  "Which companies have promoter shares encumbered?",
];
const RANGES = { "1M": 30, "1Y": 365 };                       // chart ranges match the API's 1M and 1Y moves

const STEPS = [
  { icon: "plan", t: "Plan", d: "Splits the question and checks coverage. Commentary is answered only for companies with documents." },
  { icon: "db", t: "Retrieve", d: "SQL on point-in-time figures, hybrid search over reports and calls, and the analysis engines." },
  { icon: "shield", t: "Verify", d: "Every number must match a tool output and every claim must cite its source, or it goes back." },
  { icon: "pen", t: "Write", d: "A cited answer with page links, or a refusal that states the reason." },
  { icon: "replay", t: "Audit", d: "Plan, SQL, chunks, model versions and outputs are stored, so any answer can be replayed." },
];

export async function render(page) {
  const demo = state.demo;
  const n = state.companies.length || 26;
  const withDocs = state.companies.filter((c) => c.doc_coverage).length;
  const examples = demo ? DEMO_EXAMPLES : EXAMPLES;
  page.classList.add("ov");
  page.innerHTML = `
    <section class="ov-hero">
      <canvas class="ov-wave" id="ov-wave" aria-hidden="true"></canvas>
      <div class="ov-copy">
        <span class="eyebrow">Equity research · India</span>
        <h1 class="ov-title"><span class="ln"><span>Ask about Indian tech stocks.</span></span>
          <span class="ln"><span class="grad-text">Get answers you can check.</span></span></h1>
        <p class="lede">${demo
          ? `This hosted demo answers questions about ${n} listed IT, AI and fintech companies from filed figures, prices and
             governance data. Every number is checked against its source before you see it; document search runs in the
             full local system.`
          : `FinSight answers questions about ${n} listed IT, AI and fintech companies from filed figures, annual reports and
             earnings-call transcripts. Every number is checked against its source before you see it, and when it cannot
             check, it says so.`}</p>
        <form class="composer ov-ask" id="ov-ask" autocomplete="off">
          <div class="composer-inner">
            <textarea id="ov-q" rows="1" aria-label="Your question" placeholder="Ask about revenue, margins, governance${demo ? "" : " or what management said"}…"></textarea>
            <button class="send" type="submit" aria-label="Ask">${icon("send", 18)}</button>
          </div>
        </form>
        <div class="ov-chips">${examples.map((q, i) => `<button class="chip" style="--i:${i}" data-q="${esc(q)}">${esc(q)}</button>`).join("")}</div>
        <div class="ov-start"><button class="btn sm" id="ov-tour">${icon("spark", 14)} Take the 60-second tour</button>
          <a class="ov-link" href="#/about">How FinSight works ${icon("arrow", 14)}</a></div>
      </div>
      <aside class="card ov-index" id="ov-index"><div class="skeleton" style="height:100%"></div></aside>
    </section>

    <section class="ov-front" id="ov-front" hidden aria-live="polite"></section>

    <section class="ov-do" aria-labelledby="ov-do-h">
      <h2 class="section" id="ov-do-h">What you can do here</h2>
      <div class="do-grid">
        <a class="card do" href="#/ask"><span class="n">01</span><span class="ic">${icon("ask", 18)}</span><b>Ask a question</b>
          <p>Plain English in, a cited answer out. Every number is checked against its source${demo ? "" : "; commentary comes from annual reports and call transcripts"}.</p><span class="go">Ask ${icon("arrow", 13)}</span></a>
        <a class="card do" href="#/companies"><span class="n">02</span><span class="ic">${icon("companies", 18)}</span><b>Open a company</b>
          <p>Results, margins, price against NIFTY IT, governance flags and a downloadable research note.</p><span class="go">Companies ${icon("arrow", 13)}</span></a>
        <a class="card do" href="#/screener"><span class="n">03</span><span class="ic">${icon("screener", 18)}</span><b>Compare all ${n}</b>
          <p>Rank the companies on one measure for any recent year or quarter, or plot growth against margin.</p><span class="go">Compare ${icon("arrow", 13)}</span></a>
        <a class="card do" href="#/trust"><span class="n">04</span><span class="ic">${icon("shield", 18)}</span><b>Check the checks</b>
          <p>Filing errors FinSight caught, its own mistakes, and how it held up against trick questions.</p><span class="go">Trust ${icon("arrow", 13)}</span></a>
      </div>
    </section>

    <div class="ov-stats" id="ov-stats">
      <div class="card ov-stat beam" style="--i:0"><div class="k">Companies covered</div><div class="v"><span data-n="${n}">0</span></div>
        <div class="f">${withDocs ? `${withDocs} with annual reports and call transcripts` : "figures, prices and governance"}</div></div>
      <div class="card ov-stat beam" style="--i:1" id="st-xc"><div class="k">XBRL and PDF figures agree</div><div class="v skeleton-text">…</div><div class="f">&nbsp;</div></div>
      <div class="card ov-stat beam" style="--i:2" id="st-fl"><div class="k">Open data-quality flags</div><div class="v skeleton-text">…</div><div class="f">&nbsp;</div></div>
      <div class="card ov-stat beam" style="--i:3" id="st-rt"><div class="k">Invented figures, red-team tests</div><div class="v skeleton-text">…</div><div class="f">&nbsp;</div></div>
    </div>

    <div class="ov-bar">
      <div><h2 class="section">Market</h2><span class="faint" id="ov-through"></span></div>
      <div class="range" id="ov-win" role="group" aria-label="Move window"></div>
    </div>
    <div class="bento">
      <section class="card b-movers beam" id="ov-movers"><div class="skeleton" style="height:260px"></div></section>
      <section class="card b-breadth beam" id="ov-breadth"><div class="skeleton" style="height:260px"></div></section>
      <section class="card b-results beam" id="ov-results"><div class="skeleton" style="height:260px"></div></section>
    </div>

    <section class="card yr-card" id="ov-race" aria-labelledby="yr-h">
      <div class="scene-head">
        <div><h3 id="yr-h">The year in motion</h3>
          <p>Every company's share-price change over the past year, replayed week by week from adjusted closing prices.
            Bars slide past each other as the leaders change; the dashed line is NIFTY IT. Drag the slider to stop on any
            week, hover for the figures, click a bar to open the company.</p></div>
      </div>
      <div id="yr-body"><div class="skeleton" style="height:420px"></div></div>
    </section>

    <section class="card scene-card sky-card" id="ov-sky">
      <div class="sky-glow" aria-hidden="true"></div>
      <div class="scene-head">
        <div><h3>The market in 3D</h3>
          <p>One bar per company, in rows by segment. Bars rise above the glass floor for gains and sink below it for
            losses; height is the price move over the window. Drag to turn it, hover for the figures, click a bar to open
            the company.</p></div>
        <div class="scene-tools">
          <div class="range" id="sky-win" role="group" aria-label="Move window"></div>
          <button class="icon-btn" id="sky-spin" aria-label="Pause rotation" aria-pressed="false">${PAUSE}</button>
          <button class="icon-btn" id="sky-reset" aria-label="Reset view">${icon("replay", 16)}</button>
        </div>
      </div>
      <canvas class="scene-canvas" id="sky-canvas" role="img" tabindex="0" aria-label="3D market skyline"></canvas>
      <div class="scene-foot">
        <div class="scene-legend">${Object.entries(SEG).map(([s, c]) => `<span><i style="background:${c}"></i>${esc(s)}</span>`).join("")}</div>
        <span class="scene-hint">Drag or use <kbd>←</kbd><kbd>→</kbd><kbd>↑</kbd><kbd>↓</kbd> · the same moves as Top movers and Breadth, in 2D</span>
      </div>
    </section>

    <h2 class="section ov-how-title">How an answer is made</h2>
    <section class="ov-how">${STEPS.map((s, i) => `
      <div class="card how-step" style="--i:${i}"><div class="how-ic">${icon(s.icon, 18)}</div>
        <div class="how-n">0${i + 1}</div><b>${esc(s.t)}</b><p>${esc(s.d)}</p></div>`).join("")}
      <div class="how-line" aria-hidden="true"><i></i></div>
    </section>`;

  // ------------------------------------------------------------------------------------------- ask box --
  const form = $("#ov-ask", page), ta = $("#ov-q", page);
  const go = (q) => { q = q.trim(); if (q) window.finsightAsk(q); };
  form.addEventListener("submit", (e) => { e.preventDefault(); go(ta.value); });
  ta.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); go(ta.value); } });
  ta.addEventListener("input", () => { ta.style.height = "auto"; ta.style.height = `${Math.min(ta.scrollHeight, 160)}px`; });
  $(".ov-chips", page).addEventListener("click", (e) => { const b = e.target.closest("[data-q]"); if (b) go(b.dataset.q); });
  $("#ov-tour", page).addEventListener("click", () => startTour());
  const offerT = setTimeout(offerTour, 1600);                 // after the intro has played
  const unoffer = () => { clearTimeout(offerT); document.querySelector(".tour-offer")?.remove(); };
  $$("[data-n]", page).forEach((el) => countUp(el, Number(el.dataset.n), { dur: 900 }));
  const unwave = waveField($("#ov-wave", page));

  // ------------------------------------------------------------------------------------------ data --
  const raceP = api("/market/race", asOfParam()).catch(() => null);
  const [mktR, feedR, trustR, rtR] = await Promise.allSettled([marketData(), resultsData(6), api("/trust"), api("/redteam/latest")]);
  if (!page.isConnected) return;
  stats(page, trustR.status === "fulfilled" ? trustR.value : null, rtR.status === "fulfilled" ? rtR.value : null);
  results($("#ov-results", page), feedR.status === "fulfilled" ? feedR.value : []);

  const mkt = mktR.status === "fulfilled" ? mktR.value : null;
  if (!mkt) {
    for (const id of ["#ov-index", "#ov-movers", "#ov-breadth"]) $(id, page).innerHTML = `<div class="faint">${icon("alert", 15)} Prices are unavailable right now.</div>`;
    $("#ov-sky", page).hidden = true;
    $("#ov-race", page).hidden = true;
    return () => { hideTip(); unwave(); unoffer(); };
  }
  $("#ov-through", page).textContent = `Closes to ${shortDate(mkt.through)}, from adjusted prices`;
  frontPage($("#ov-front", page), mkt);
  let win = sessionStorage.getItem("finsight-window") || "1D";
  const winEl = $("#ov-win", page), skyWin = $("#sky-win", page);
  const sky = skyline($("#sky-canvas", page), mkt, { window: win, onPick: (sym) => (location.hash = `#/company/${sym}`) });
  const paint = () => {
    const btns = WINDOWS.map((w) => `<button data-w="${w}" class="${w === win ? "active" : ""}" aria-pressed="${w === win}">${w}</button>`).join("");
    winEl.innerHTML = btns;
    skyWin.innerHTML = btns;
    movers($("#ov-movers", page), mkt, win);
    breadth($("#ov-breadth", page), mkt, win);
    sky.setWindow(win);
  };
  const pickWin = (e) => {
    const b = e.target.closest("[data-w]");
    if (!b || b.dataset.w === win) return;
    win = b.dataset.w;
    sessionStorage.setItem("finsight-window", win);
    paint();
  };
  winEl.addEventListener("click", pickWin);
  skyWin.addEventListener("click", pickWin);
  const spinBtn = $("#sky-spin", page);
  const spinUi = (on) => {
    spinBtn.innerHTML = on ? PAUSE : PLAY;
    spinBtn.setAttribute("aria-label", on ? "Pause rotation" : "Resume rotation");
    spinBtn.setAttribute("aria-pressed", String(!on));
  };
  spinUi(sky.spinning());
  spinBtn.addEventListener("click", () => spinUi(sky.toggleSpin()));
  $("#sky-reset", page).addEventListener("click", () => sky.reset());
  $("#sky-canvas", page).addEventListener("keydown", (e) => {
    const k = { ArrowLeft: [-0.12, 0], ArrowRight: [0.12, 0], ArrowUp: [0, -0.08], ArrowDown: [0, 0.08] }[e.key];
    if (k) { e.preventDefault(); sky.nudge(...k); }
  });
  paint();
  const ix = indexCard($("#ov-index", page), mkt);
  let unrace = () => {};
  raceP.then((r) => {
    if (!page.isConnected) return;
    if (!r?.dates?.length) { $("#ov-race", page).hidden = true; return; }
    unrace = yearRace($("#yr-body", page), r, { onPick: (sym) => (location.hash = `#/company/${sym}`) });
  });
  return () => { hideTip(); ix?.(); sky.stop(); unwave(); unoffer(); unrace(); };
}

// ------------------------------------------------------------------------------------------ front page --
// The day's market headline, written by code from /market (no language model): the index move in words, the best and
// worst company on the day, breadth, and the best and worst over a year. Every figure is a field of the payload.
function frontPage(host, mkt) {
  const ix = mkt.index;
  const day = mkt.companies.filter((c) => typeof c.chg?.["1D"] === "number").sort((a, b) => b.chg["1D"] - a.chg["1D"]);
  if (!ix || typeof ix.chg?.["1D"] !== "number" || day.length < 2) return;
  const v = ix.chg["1D"];
  const verb = v > 0 ? "rises" : v < 0 ? "falls" : "is flat";
  const best = day[0], worst = day.at(-1);
  const up = day.filter((c) => c.chg["1D"] > 0).length, down = day.filter((c) => c.chg["1D"] < 0).length;
  const year = mkt.companies.filter((c) => typeof c.chg?.["1Y"] === "number").sort((a, b) => b.chg["1Y"] - a.chg["1Y"]);
  const head = `NIFTY IT ${verb}${v ? ` ${Math.abs(v).toFixed(2)}%` : ""}; ${best.name} ${best.chg["1D"] > 0 ? "leads" : "falls least"}, ${worst.name} ${worst.chg["1D"] < 0 ? "lags" : "trails"}`;
  host.innerHTML = `
    <div class="kicker">Market close · ${esc(shortDate(mkt.through))} · written from the day's prices</div>
    <h2>${esc(head)}</h2>
    <p>${up} of ${day.length} companies rose and ${down} fell. Best on the day: ${esc(best.name)} ${move(best.chg["1D"])};
      worst: ${esc(worst.name)} ${move(worst.chg["1D"])}.${year.length > 1 ? ` Over a year, ${esc(year[0].name)} ${move(year[0].chg["1Y"])}
      and ${esc(year.at(-1).name)} ${move(year.at(-1).chg["1Y"])}.` : ""}</p>
    <div class="stamp"><b>${esc(indian(ix.last, 2))}</b>NIFTY IT close<br>${move(v)} on the day</div>`;
  host.hidden = false;
}

// -------------------------------------------------------------------------------------------- stat tiles --
function stats(page, trust, rt) {
  const set = (id, value, foot, count) => {
    const el = $(id, page);
    if (value === null) { el.remove(); return; }
    el.querySelector(".v").className = "v";
    el.querySelector(".v").innerHTML = value;
    el.querySelector(".f").textContent = foot;
    const c = el.querySelector("[data-n]");
    if (c) countUp(c, count, { dur: 900 });
  };
  const cc = trust?.crosscheck;
  set("#st-xc", cc ? `<span data-n="${cc.matched}">0</span><small> / ${esc(indian(cc.compared))}</small>` : null,
    cc ? `${cc.mismatched} differences, each documented` : "", cc?.matched);
  set("#st-fl", trust ? `<span data-n="${trust.flags.open}">0</span>` : null,
    trust ? (trust.flags.open ? "awaiting review" : "every difference is explained") : "", trust?.flags.open);
  const s = rt?.summary;
  set("#st-rt", s ? `<span data-n="${s.ungrounded_figures}">0</span><small> in ${esc(s.n)} trick questions</small>` : null,
    s ? `red-team run of ${shortDate(rt.date)}` : "", s?.ungrounded_figures);
}

// ------------------------------------------------------------------------------------------ NIFTY IT card --
function indexCard(host, mkt) {
  const ix = mkt.index;
  if (!ix || !ix.history?.length) { host.innerHTML = `<div class="faint">${icon("alert", 15)} No index prices stored.</div>`; return null; }
  let range = "1Y";
  host.innerHTML = `
    <div class="ix-head">
      <div><div class="ix-name">NIFTY IT <span class="faint">index</span></div>
        <div class="faint ix-sub">Close on ${esc(shortDate(ix.date))}</div></div>
      <div class="ix-tools"><button class="btn sm ix-replay" id="ix-replay" aria-label="Replay the chart">${icon("replay", 13)} Replay</button>
        <div class="range" id="ix-range">${Object.keys(RANGES).map((r) => `<button data-r="${r}" class="${r === range ? "active" : ""}">${r}</button>`).join("")}</div></div>
    </div>
    <div class="ix-num"><span class="num" id="ix-last">0</span><span id="ix-mv"></span></div>
    <div class="ix-chart" id="ix-chart"></div>
    <div class="ix-moves">${WINDOWS.map((w) => `<div><span class="faint">${w}</span>${move(ix.chg[w], { nd: 1 })}</div>`).join("")}</div>`;
  const chart = $("#ix-chart", host), lastEl = $("#ix-last", host), subEl = $(".ix-sub", host);
  let ctl = null;
  const draw = (animate = !REDUCED) => {
    const cut = new Date(new Date(ix.date).getTime() - RANGES[range] * 864e5).toISOString().slice(0, 10);
    const pts = ix.history.filter((p) => p[0] >= cut);
    $("#ix-mv", host).innerHTML = `${move(ix.chg[range])}<span class="faint"> ${esc(WINDOW_LABEL[range])}</span>`;
    ctl?.cancel();
    if (host.classList.contains("replaying")) finish();   // a range switch ends a replay cleanly
    ctl = lineChart(chart, pts.length > 1 ? pts : ix.history, { animate });
  };
  const finish = () => { lastEl.textContent = indian(ix.last, 2); subEl.textContent = `Close on ${shortDate(ix.date)}`; host.classList.remove("replaying"); };
  const replay = () => {
    host.classList.add("replaying");
    ctl.replay((p) => { lastEl.textContent = indian(p[1], 2); subEl.textContent = `Replaying · ${shortDate(p[0])}`; }, finish);
  };
  $("#ix-replay", host).addEventListener("click", replay);
  $("#ix-range", host).addEventListener("click", (e) => {
    const b = e.target.closest("[data-r]");
    if (!b || b.dataset.r === range) return;
    range = b.dataset.r;
    $$("#ix-range button", host).forEach((x) => x.classList.toggle("active", x === b));
    draw();
  });
  if (REDUCED) { draw(false); finish(); } else { draw(false); replay(); }   // the year plays once on arrival
  const onResize = () => draw(false);
  addEventListener("resize", onResize);
  return () => { ctl?.cancel(); removeEventListener("resize", onResize); };
}

function niceTicks(lo, hi, count = 3) {
  const raw = (hi - lo) / count, mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s >= raw) || raw;
  const out = [];
  for (let t = Math.ceil(lo / step) * step; t <= hi; t += step) out.push(t);
  return out;
}

// One series, so no legend: a 2px line, a soft area, recessive gridlines, first and last dates, and a crosshair
// tooltip with the date and close. The line is drawn in, unless motion is reduced.
function lineChart(host, pts, { animate = false } = {}) {
  const W = 600, H = 200, vals = pts.map((p) => p[1]);
  let lo = Math.min(...vals), hi = Math.max(...vals);
  const pad = (hi - lo) * 0.1 || hi * 0.01 || 1;
  lo -= pad; hi += pad;
  const x = (i) => (i / (pts.length - 1)) * W, y = (v) => H - ((v - lo) / (hi - lo)) * H;
  const d = pts.map((p, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(p[1]).toFixed(1)}`).join("");
  const ticks = niceTicks(lo, hi);
  const nd = hi - lo < 50 ? 1 : 0;
  host.innerHTML = `<div class="ix-plot" role="img" aria-label="NIFTY IT closing level from ${esc(shortDate(pts[0][0]))}
      (${esc(indian(pts[0][1], 2))}) to ${esc(shortDate(pts.at(-1)[0]))} (${esc(indian(pts.at(-1)[1], 2))})">
      <svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" aria-hidden="true">
        <defs><linearGradient id="ixg" x1="0" y1="0" x2="0" y2="1"><stop offset="0" style="stop-color:var(--accent);stop-opacity:.32"/>
          <stop offset="1" style="stop-color:var(--accent);stop-opacity:0"/></linearGradient>
          <clipPath id="ixclip"><rect x="0" y="0" width="${W}" height="${H}"/></clipPath></defs>
        ${ticks.map((t) => `<line class="gl" x1="0" x2="${W}" y1="${y(t).toFixed(1)}" y2="${y(t).toFixed(1)}"/>`).join("")}
        <g clip-path="url(#ixclip)"><path class="ar" d="${d}L${W},${H}L0,${H}Z" fill="url(#ixg)"/>
        <path class="ln${animate ? " draw" : ""}" d="${d}" pathLength="1000"/></g>
      </svg>
      ${ticks.map((t) => `<span class="yl" style="top:${((y(t) / H) * 100).toFixed(2)}%">${esc(indian(t, nd))}</span>`).join("")}
      <i class="xh"></i><i class="xd"></i>
    </div>
    <div class="ix-x"><span>${esc(shortDate(pts[0][0]))}</span><span>${esc(shortDate(pts.at(-1)[0]))}</span></div>`;
  const plot = $(".ix-plot", host), xh = $(".xh", host), xd = $(".xd", host);
  plot.addEventListener("pointermove", (e) => {
    const r = plot.getBoundingClientRect();
    const i = Math.max(0, Math.min(pts.length - 1, Math.round(((e.clientX - r.left) / r.width) * (pts.length - 1))));
    const left = `${(x(i) / W) * 100}%`;
    xh.style.left = left; xd.style.left = left; xd.style.top = `${(y(pts[i][1]) / H) * 100}%`;
    plot.classList.add("hover");
    showTip(`<b>${esc(shortDate(pts[i][0]))}</b><div class="row"><span>Close</span><b class="num">${esc(indian(pts[i][1], 2))}</b></div>`, e.clientX, e.clientY);
  });
  plot.addEventListener("pointerleave", () => { plot.classList.remove("hover"); hideTip(); });

  const clip = $("#ixclip rect", host);
  let raf = 0;
  const cancel = () => { cancelAnimationFrame(raf); raf = 0; clip.setAttribute("width", W); plot.classList.remove("replaying"); };
  // Replays the series left to right over about four seconds; onPoint gets each [date, close] as the edge passes it.
  const replay = (onPoint, onDone) => {
    cancel();
    plot.classList.add("replaying");
    const dur = 4200;
    let start = 0, shown = -1;
    const step = (now) => {
      start ||= now;
      const p = Math.min(1, (now - start) / dur), e = 1 - (1 - p) ** 2;
      const i = Math.round(e * (pts.length - 1));
      if (i !== shown) {
        shown = i;
        clip.setAttribute("width", x(i).toFixed(1));
        const left = `${(x(i) / W) * 100}%`;
        xh.style.left = left; xd.style.left = left; xd.style.top = `${(y(pts[i][1]) / H) * 100}%`;
        onPoint(pts[i]);
      }
      if (p < 1 && host.isConnected) raf = requestAnimationFrame(step);
      else { raf = 0; clip.setAttribute("width", W); plot.classList.remove("replaying"); onDone?.(); }
    };
    raf = requestAnimationFrame(step);
  };
  return { replay, cancel };
}

// ------------------------------------------------------------------------------------------------ movers --
function movers(host, mkt, win) {
  const rows = mkt.companies.filter((c) => c.chg[win] !== null && c.chg[win] !== undefined);
  const sorted = [...rows].sort((a, b) => b.chg[win] - a.chg[win]);
  const up = sorted.filter((c) => c.chg[win] > 0).slice(0, 5);
  const down = sorted.filter((c) => c.chg[win] < 0).slice(-5).reverse();
  const max = Math.max(0.01, ...rows.map((c) => Math.abs(c.chg[win])));
  const row = (c, i) => `<a class="mv-row" href="#/company/${esc(c.symbol)}" style="--i:${i}" title="${esc(c.name)}">
      <i class="seg-dot" style="background:${SEG[c.segment]}"></i><b>${esc(c.symbol)}</b>
      <span class="bar ${c.chg[win] > 0 ? "up" : "down"}"><i style="--w:${((Math.abs(c.chg[win]) / max) * 100).toFixed(1)}%"></i></span>
      ${move(c.chg[win])}</a>`;
  host.innerHTML = `<div class="b-head"><h3>${icon("up", 15)} Top movers</h3><span class="faint">${esc(WINDOW_LABEL[win])}</span></div>
    <div class="mv-label">Rose most</div>${up.map(row).join("") || '<div class="faint mv-none">No company rose.</div>'}
    <div class="mv-label">Fell most</div>${down.map(row).join("") || '<div class="faint mv-none">No company fell.</div>'}`;
  grow(host);
}

// ------------------------------------------------------------------------------------------------ breadth --
function breadth(host, mkt, win) {
  const count = (rows) => {
    const up = rows.filter((c) => c.chg[win] > 0).length, dn = rows.filter((c) => c.chg[win] < 0).length;
    return { up, dn, flat: rows.length - up - dn, n: rows.length };
  };
  const all = count(mkt.companies);
  const bar = (k) => `<div class="br-bar" aria-hidden="true">
      ${k.up ? `<i class="up" style="--w:${(k.up / k.n) * 100}%"></i>` : ""}${k.flat ? `<i class="flat" style="--w:${(k.flat / k.n) * 100}%"></i>` : ""}${k.dn ? `<i class="down" style="--w:${(k.dn / k.n) * 100}%"></i>` : ""}</div>`;
  const counts = (k) => `<span class="mv up"><i>▲</i>${k.up}</span><span class="mv down"><i>▼</i>${k.dn}</span>${k.flat ? `<span class="mv flat"><i>■</i>${k.flat}</span>` : ""}`;
  host.innerHTML = `<div class="b-head"><h3>${icon("chart", 15)} Breadth</h3><span class="faint">${esc(WINDOW_LABEL[win])}</span></div>
    <div class="br-all"><div><span class="br-big num">${all.up}</span><span class="faint"> of ${all.n} rose</span></div>${counts(all)}</div>
    ${bar(all)}
    <div class="br-segs">${Object.keys(SEG).map((s, i) => {
      const rows = mkt.companies.filter((c) => c.segment === s);
      const k = count(rows);
      const ranked = rows.filter((c) => c.chg[win] !== null && c.chg[win] !== undefined).sort((a, b) => b.chg[win] - a.chg[win]);
      const ends = ranked.length > 1 ? `<div class="br-ends">
          <a href="#/company/${esc(ranked[0].symbol)}"><span class="faint">Best</span> <b>${esc(ranked[0].symbol)}</b> ${move(ranked[0].chg[win])}</a>
          <a href="#/company/${esc(ranked.at(-1).symbol)}"><span class="faint">Worst</span> <b>${esc(ranked.at(-1).symbol)}</b> ${move(ranked.at(-1).chg[win])}</a></div>` : "";
      return `<div class="br-row" style="--i:${i}"><div class="br-top"><span><i class="seg-dot" style="background:${SEG[s]}"></i>${esc(s)}</span>
        <span class="br-c">${counts(k)}</span></div>${bar(k)}${ends}</div>`;
    }).join("")}</div>
    <div class="b-foot faint">Companies whose share price rose or fell over the window, by segment.</div>`;
  grow(host);
}

// ------------------------------------------------------------------------------------------------ results --
function results(host, feed) {
  if (!feed.length) { host.innerHTML = `<div class="faint">${icon("alert", 15)} No results filings found.</div>`; return; }
  host.innerHTML = `<div class="b-head"><h3>${icon("doc", 15)} Latest results filed</h3><a class="faint" href="#/companies">All companies</a></div>
    <div class="rs-list">${feed.map((f, i) => `
      <a class="rs-row" href="#/company/${esc(f.symbol)}" style="--i:${i}" title="${esc(f.name)}">
        <div class="rs-l"><b>${esc(f.symbol)}</b><span class="faint">${esc(f.period)} · filed ${esc(shortDate(f.filed))}</span></div>
        <div class="rs-r"><span class="num">₹${esc(indian(f.revenue_cr, 0))}<small> cr</small></span>${move(f.revenue_yoy, { nd: 1 })}</div>
      </a>`).join("")}</div>
    <div class="b-foot faint">Quarterly revenue; change on the same quarter a year earlier.</div>`;
}

// bars grow from zero on the next frame (instantly when motion is reduced)
function grow(host) {
  if (REDUCED) { host.classList.add("grown"); return; }
  host.classList.remove("grown");
  requestAnimationFrame(() => requestAnimationFrame(() => host.classList.add("grown")));
}
