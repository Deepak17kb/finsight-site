// The year in motion: a bar race of every company's share-price change since the start of the window, one frame per
// trading week (GET /market/race). Bars slide into rank order as the weeks play; a dashed line marks NIFTY IT.
// Colour is the segment (with a legend); the sign is in the label and the side of the zero line, never colour alone.
// Smooth: values are interpolated between weeks, only transforms and text-node data change (replacing text nodes
// cost ~10 ms of layout a frame), and drawing stops off screen.
import { $, $$, esc, icon, indian, SEG, REDUCED, showTip, hideTip } from "./lib.js";
import { shortDate } from "./market.js";

const ROW = 23;                                      // px per row
const MS_PER_WEEK = 260;
const PLAY = '<svg viewBox="0 0 24 24" width="16" height="16" fill="currentColor"><path d="M8 5v14l11-7z"/></svg>';
const PAUSE = '<svg viewBox="0 0 24 24" width="16" height="16" fill="currentColor"><path d="M7 5h4v14H7zM13 5h4v14h-4z"/></svg>';
const sign = (v, nd = 1) => (v === null || v === undefined ? "n/a" : `${v > 0 ? "+" : v < 0 ? "−" : ""}${indian(Math.abs(v), nd)}%`);

function ticks(lo, hi) {
  const raw = (hi - lo) / 4, mag = 10 ** Math.floor(Math.log10(raw || 1));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s >= raw) || raw;
  const out = [];
  for (let t = Math.ceil(lo / step) * step; t <= hi + 1e-9; t += step) out.push(Math.round(t * 100) / 100);
  return out;
}

export function yearRace(host, data, { onPick } = {}) {
  const N = data.dates.length, cos = data.companies.filter((c) => c.values.some((v) => v !== null));
  if (N < 2 || !cos.length) { host.innerHTML = `<div class="faint">${icon("alert", 15)} Not enough prices for a race.</div>`; return () => {}; }
  const all = [...cos.flatMap((c) => c.values), ...(data.index?.values || [])].filter((v) => v !== null);
  let lo = Math.min(0, ...all), hi = Math.max(0, ...all);
  const span = hi - lo || 1;
  lo -= span * 0.04; hi += span * 0.1;                 // room for the value labels on the right
  const pos = (v) => (v - lo) / (hi - lo);
  const last = (c) => c.values.at(-1);
  const final = [...cos].sort((a, b) => (last(b) ?? -1e9) - (last(a) ?? -1e9));

  host.innerHTML = `
    <div class="yr-top">
      <div class="yr-now"><span class="k">Week of</span><b class="yr-date" id="yr-date"></b></div>
      <div class="yr-lead" aria-hidden="true"><span class="k">Leader</span><b id="yr-lsym"></b> <span class="num" id="yr-lval"></span></div>
      ${data.index ? '<div class="yr-lead yr-ixr" aria-hidden="true"><span class="k">NIFTY IT</span><b class="num" id="yr-ixv"></b></div>' : ""}
      <div class="yr-ctrl">
        <button class="icon-btn yr-play" id="yr-play" aria-label="Play">${PLAY}</button>
        <input class="yr-scrub" id="yr-scrub" type="range" min="0" max="${N - 1}" step="0.01" value="${N - 1}" aria-label="Week">
      </div>
    </div>
    <div class="yr-legend">${Object.entries(SEG).map(([s, c]) => `<span><i style="background:${c}"></i>${esc(s)}</span>`).join("")}
      ${data.index ? '<span><i class="ix"></i>NIFTY IT</span>' : ""}</div>
    <div class="yr-board" style="height:${cos.length * ROW + 26}px">
      <div class="yr-axis" aria-hidden="true">${ticks(lo, hi).map((t) => `<i class="${t === 0 ? "zero" : ""}" style="left:${(pos(t) * 100).toFixed(2)}%"><span>${t > 0 ? "+" : ""}${t}%</span></i>`).join("")}
        ${data.index ? '<b class="yr-ix" id="yr-ix"></b>' : ""}</div>
      ${cos.map((c) => `<div class="yr-row" data-sym="${esc(c.symbol)}">
        <span class="yr-lbl">${esc(c.symbol)}</span>
        <div class="yr-track"><i class="yr-bar" style="background:${SEG[c.segment] || "var(--text-3)"}"></i><span class="yr-val"><b></b></span></div>
      </div>`).join("")}
    </div>
    <details class="yr-table"><summary>${icon("table", 14)} Final week as a table</summary>
      <table class="table"><thead><tr><th>Company</th><th>Segment</th><th>Change since ${esc(shortDate(data.from))}</th></tr></thead>
      <tbody>${final.map((c) => `<tr><td>${esc(c.name)}</td><td>${esc(c.segment)}</td><td class="num">${esc(sign(last(c)))}</td></tr>`).join("")}
      ${data.index ? `<tr><td><b>NIFTY IT</b></td><td>index</td><td class="num">${esc(sign(data.index.values.at(-1)))}</td></tr>` : ""}</tbody></table></details>
    <p class="sr-only" id="yr-sr" aria-live="polite"></p>`;

  const tn = (el) => { if (!el) return null; el.textContent = " "; return el.firstChild; };   // one text node, updated in place
  const rows = $$(".yr-row", host).map((el, k) => ({ el, c: cos[k], bar: $(".yr-bar", el), val: $(".yr-val", el), txt: tn($(".yr-val b", el)), y: null, yShown: null, label: "" }));
  const ixEl = $("#yr-ix", host), scrub = $("#yr-scrub", host), btn = $("#yr-play", host);
  const dateT = tn($("#yr-date", host)), lsymT = tn($("#yr-lsym", host)), lvalT = tn($("#yr-lval", host)), ixT = tn($("#yr-ixv", host));
  const put = (node, s) => { if (node && node.data !== s) node.data = s; };
  let t = N - 1, playing = false, raf = 0, lastNow = 0, lastDraw = 0, dragging = false, played = false;

  const at = (vals, f) => {
    const i = Math.floor(f), k = f - i, a = vals[i], b = vals[Math.min(N - 1, i + 1)];
    if (a === null && b === null) return null;
    if (a === null) return k > 0.5 ? b : null;
    if (b === null) return a;
    return a + (b - a) * k;
  };
  const render = (f, dt = 0) => {
    const ease = playing && dt > 0 ? 1 - Math.exp(-dt / 140) : 1;
    const vs = rows.map((r) => at(r.c.values, f));
    const order = rows.map((_, k) => k).sort((a, b) => (vs[b] ?? -1e9) - (vs[a] ?? -1e9));
    order.forEach((k, rank) => {
      const r = rows[k], v = vs[k];
      const target = rank * ROW;
      r.y = r.y === null || ease === 1 ? target : r.y + (target - r.y) * ease;
      if (r.yShown === null || Math.abs(r.y - r.yShown) > 0.05) { r.yShown = r.y; r.el.style.transform = `translateY(${r.y.toFixed(2)}px)`; }
      if (v === null) { r.bar.style.opacity = "0"; r.val.style.opacity = "0"; return; }
      const x0 = pos(Math.min(0, v)), x1 = pos(Math.max(0, v));
      r.bar.style.opacity = "1"; r.val.style.opacity = "1";
      r.bar.style.transform = `translateX(${(x0 * 100).toFixed(3)}%) scaleX(${Math.max(0.002, x1 - x0).toFixed(4)})`;
      r.val.style.transform = `translateX(${(x1 * 100).toFixed(3)}%)`;
      const s = sign(v);
      if (s !== r.label) { r.label = s; r.txt.data = s; }
    });
    const iv = data.index ? at(data.index.values, f) : null;
    if (ixEl && iv !== null) { ixEl.style.transform = `translateX(${(pos(iv) * 100).toFixed(3)}%)`; put(ixT, sign(iv)); }
    put(dateT, shortDate(data.dates[Math.round(f)]));
    const top = rows[order[0]];
    put(lsymT, top.c.symbol); put(lvalT, sign(vs[order[0]]));
    if (!dragging) scrub.value = String(f);
  };
  const announce = () => {
    const f = Math.round(t), best = rows.reduce((a, r) => ((at(r.c.values, f) ?? -1e9) > (at(a.c.values, f) ?? -1e9) ? r : a));
    const worst = rows.reduce((a, r) => ((at(r.c.values, f) ?? 1e9) < (at(a.c.values, f) ?? 1e9) ? r : a));
    $("#yr-sr", host).textContent = `Week of ${shortDate(data.dates[f])}: best ${best.c.name} ${sign(at(best.c.values, f))}, `
      + `worst ${worst.c.name} ${sign(at(worst.c.values, f))}${data.index ? `, NIFTY IT ${sign(at(data.index.values, f))}` : ""}.`;
  };
  const setBtn = () => { btn.innerHTML = playing ? PAUSE : PLAY; btn.setAttribute("aria-label", playing ? "Pause" : t >= N - 1 ? "Replay the year" : "Play"); };
  const tick = (now) => {
    raf = 0;
    if (!playing) return;
    const dt = Math.min(64, now - lastNow); lastNow = now;
    t = Math.min(N - 1, t + dt / MS_PER_WEEK);
    if (now - lastDraw >= 15 || t >= N - 1) { render(t, now - lastDraw); lastDraw = now; }
    if (t >= N - 1) { playing = false; host.classList.remove("playing"); render(t); setBtn(); announce(); return; }
    raf = requestAnimationFrame(tick);
  };
  const play = () => {
    if (t >= N - 1) t = 0;
    playing = true; played = true; host.classList.add("playing");
    lastNow = lastDraw = performance.now(); setBtn();
    if (!raf) raf = requestAnimationFrame(tick);
  };
  const pause = () => { playing = false; host.classList.remove("playing"); cancelAnimationFrame(raf); raf = 0; render(t); setBtn(); announce(); };

  btn.addEventListener("click", () => (playing ? pause() : play()));
  scrub.addEventListener("input", () => { dragging = true; if (playing) pause(); t = Number(scrub.value); render(t); });
  scrub.addEventListener("change", () => { dragging = false; t = Math.round(Number(scrub.value)); render(t); announce(); });
  host.addEventListener("pointerover", (e) => {
    const row = e.target.closest(".yr-row"); if (!row) return;
    const r = rows.find((x) => x.el === row), v = at(r.c.values, Math.round(t));
    showTip(`<b>${esc(r.c.name)}</b><div class="row"><span>${esc(r.c.segment)}</span></div>
      <div class="row"><span>Since ${esc(shortDate(r.c.since > data.from ? r.c.since : data.from))}</span><b class="num">${esc(sign(v))}</b></div>
      <div class="row"><span>Week of</span><b>${esc(shortDate(data.dates[Math.round(t)]))}</b></div>`, e.clientX, e.clientY);
  });
  host.addEventListener("pointerout", (e) => { if (e.target.closest(".yr-row")) hideTip(); });
  host.addEventListener("click", (e) => { const row = e.target.closest(".yr-row"); if (row) onPick?.(row.dataset.sym); });

  // Start on the final week; the first time the board scrolls into view, play the year from the start.
  render(t); setBtn(); announce();
  const io = new IntersectionObserver(([e]) => {
    if (e.isIntersecting && !played && !REDUCED) { t = 0; render(0); play(); }
    else if (!e.isIntersecting && playing) pause();
  }, { threshold: 0.35 });
  io.observe($(".yr-board", host));
  const vis = () => { if (document.hidden && playing) pause(); };
  document.addEventListener("visibilitychange", vis);
  return () => { io.disconnect(); cancelAnimationFrame(raf); document.removeEventListener("visibilitychange", vis); hideTip(); };
}
