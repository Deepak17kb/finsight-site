// Companies: a live market map (price moves over 1D/1W/1M/1Y) and all 26 companies as cards with a 60-day sparkline,
// the latest revenue, growth and margin (from the screener), filtered by segment and search and sorted with animation.
import { $, $$, api, asOfParam, esc, icon, state, SEG, segmented, crore, pct, initials, indian, showTip, hideTip, REDUCED } from "../lib.js";
import { marketData, move, spark, shortDate, WINDOWS, WINDOW_LABEL } from "../market.js";
import { companySphere } from "../scene3d.js";

// Colour intensity of a market-map tile reaches full strength at this move, per window.
const CAP = { "1D": 3, "1W": 6, "1M": 12, "1Y": 40 };

export async function render(page) {
  page.innerHTML = `
    <span class="eyebrow">Coverage universe</span>
    <h1 class="title">Companies</h1>
    <p class="lede">26 listed companies in IT services, AI and engineering, and fintech. Financials, prices and governance
      data cover all 26. Annual reports and earnings-call transcripts cover the five marked
      <span class="pill info">${icon("doc", 12)} documents</span>; management commentary is available only for those.</p>
    <section class="card scene-card uni-card" id="uni">
      <div class="uni-copy">
        <h3>The coverage universe</h3>
        <p>Each point is a company, grouped in bands by segment and linked to its nearest neighbours in the same segment.
          A ring marks the companies with annual reports and call transcripts. Drag to turn the globe; click a point to
          open the company.</p>
        <div class="uni-nums" id="uni-nums"></div>
        <div class="scene-legend">${Object.entries(SEG).map(([s, c]) => `<span><i style="background:${c}"></i>${esc(s)}</span>`).join("")}
          <span><i class="ring"></i>documents</span></div>
      </div>
      <canvas class="scene-canvas" id="uni-canvas" role="img" aria-label="Sphere of the covered companies"></canvas>
    </section>
    <section class="card mmap-card" id="mmap"><div class="skeleton" style="height:220px"></div></section>
    <div class="toolbar">
      <div class="segmented" id="seg"><button class="active" data-v="">All</button>${Object.keys(SEG).map((s) =>
        `<button data-v="${esc(s)}"><i class="seg-dot" style="background:${SEG[s]};margin-right:6px"></i>${esc(s)}</button>`).join("")}</div>
      <input class="input" id="find" placeholder="Filter by name or symbol" aria-label="Filter companies">
      <select class="select" id="sort" aria-label="Sort companies">
        <option value="">Sort: by segment</option><option value="up">Sort: biggest rise</option><option value="down">Sort: biggest fall</option>
        <option value="rev">Sort: revenue</option><option value="growth">Sort: revenue growth</option><option value="margin">Sort: operating margin</option>
        <option value="name">Sort: name</option></select>
      <span class="faint" id="count" style="margin-left:auto;font-size:13px"></span>
    </div>
    <div class="co-grid stagger" id="grid"></div>`;

  const grid = $("#grid", page);
  const cos = state.companies.length ? state.companies : await api("/companies");
  const segCount = Object.keys(SEG).map((s) => cos.filter((c) => c.segment === s).length);
  $("#uni-nums", page).innerHTML = [[cos.length, "companies"], [segCount.filter(Boolean).length, "segments"],
    [cos.filter((c) => c.doc_coverage).length, "with documents"]].map(([n, k]) => `<div><b>${n}</b><span>${k}</span></div>`).join("");
  $("#uni-canvas", page).setAttribute("aria-label", `Sphere of ${cos.length} companies: ${Object.keys(SEG).map((s, i) => `${segCount[i]} ${s}`).join(", ")}; ${cos.filter((c) => c.doc_coverage).map((c) => c.symbol).join(", ")} have documents.`);
  const globe = companySphere($("#uni-canvas", page), cos, { onPick: (sym) => (location.hash = `#/company/${sym}`) });
  const [statsRes, mktRes] = await Promise.allSettled([
    Promise.all(["revenue", "operating_margin", "revenue_yoy"].map((m) => api("/screener", { metric: m, ...asOfParam() }))),
    marketData(),
  ]);
  let stats = {};
  if (statsRes.status === "fulfilled") {
    const [rev, margin, growth] = statsRes.value;
    const by = (d) => Object.fromEntries(d.rows.map((r) => [r.symbol, r.value]));
    const r = by(rev), m = by(margin), g = by(growth);
    stats = Object.fromEntries(cos.map((c) => [c.symbol, { rev: r[c.symbol], margin: m[c.symbol], growth: g[c.symbol] }]));
    stats._period = rev.period_label;
  }
  const mkt = mktRes.status === "fulfilled" ? mktRes.value : null;
  const px = Object.fromEntries((mkt?.companies || []).map((x) => [x.symbol, x]));
  let win = sessionStorage.getItem("finsight-window") || "1D";

  grid.innerHTML = cos.map((c, i) => {
    const s = stats[c.symbol] || {}, p = px[c.symbol];
    return `<a class="card hover spot co-card" style="--i:${i};text-decoration:none;color:inherit" href="#/company/${esc(c.symbol)}"
        data-sym="${esc(c.symbol)}" data-order="${i}" data-seg="${esc(c.segment)}" data-key="${esc(`${c.name} ${c.symbol}`.toLowerCase())}">
      <span class="go">${icon("arrow", 18)}</span>
      <div class="co-top"><div class="avatar" style="--c:${SEG[c.segment]}">${esc(initials(c.symbol))}</div>
        <div style="min-width:0"><div class="co-name">${esc(c.name)}</div>
          <div class="co-sym"><span>${esc(c.symbol)}</span><i class="seg-dot" style="background:${SEG[c.segment]}"></i><span class="ell">${esc(c.segment)}</span></div></div></div>
      ${p ? `<div class="co-px"><div><span class="num co-last">₹${esc(indian(p.last, 2))}</span><span class="co-mv"></span><span class="spark-cap">60 trading days</span></div>
        ${spark(p.spark, { w: 240, h: 40, cls: "wide" })}</div>` : ""}
      <div class="co-stats">
        <div>Revenue ${esc(stats._period || "")}<b>${esc(s.rev !== undefined ? crore(s.rev).replace(" cr", "") : "n/a")}</b></div>
        <div>Growth<b>${esc(s.growth !== undefined ? (s.growth > 0 ? "+" : "") + pct(s.growth) : "n/a")}</b></div>
        <div>Op. margin<b>${esc(s.margin !== undefined ? pct(s.margin) : "n/a")}</b></div>
      </div>
      <div>${c.doc_coverage ? `<span class="pill info">${icon("doc", 12)} annual reports + calls</span>` : '<span class="pill">figures + governance</span>'}</div></a>`;
  }).join("");

  // ---------------------------------------------------------------------------------------------- market map --
  const map = $("#mmap", page);
  const drawMap = () => {
    if (!mkt) { map.innerHTML = `<div class="faint">${icon("alert", 15)} Prices are unavailable right now.</div>`; return; }
    const idx = mkt.index;
    map.innerHTML = `<div class="mmap-head">
        <div><div class="card-title" style="margin:0">${icon("chart", 15)} Market map</div>
          <div class="faint" style="font-size:12.5px">Share-price move over ${esc(WINDOW_LABEL[win])} to the close on ${esc(shortDate(mkt.through))},
            from adjusted closes. Tile colour deepens up to ±${CAP[win]}%.</div></div>
        ${idx ? `<div class="mmap-bench"><span class="faint">NIFTY IT</span><b class="num">${esc(indian(idx.last, 2))}</b>${move(idx.chg[win])}</div>` : ""}
        <div class="range" id="win">${WINDOWS.map((w) => `<button data-w="${w}" class="${w === win ? "active" : ""}">${w}</button>`).join("")}</div>
      </div>
      <div class="mmap">${Object.keys(SEG).map((seg) => {
        const rows = mkt.companies.filter((x) => x.segment === seg).sort((a, b) => (b.chg[win] ?? -1e9) - (a.chg[win] ?? -1e9));
        return `<div class="mmap-seg"><div class="mmap-label"><i class="seg-dot" style="background:${SEG[seg]}"></i>${esc(seg)}</div>
          <div class="mmap-tiles">${rows.map((x, i) => tile(x, i)).join("")}</div></div>`;
      }).join("")}</div>`;
    $("#win", map).addEventListener("click", (e) => {
      const b = e.target.closest("[data-w]");
      if (!b || b.dataset.w === win) return;
      win = b.dataset.w;
      sessionStorage.setItem("finsight-window", win);
      drawMap();
      paintCards();
      if (sort === "up" || sort === "down") reorder();
    });
  };
  const tile = (x, i) => {
    const v = x.chg[win];
    const k = v === null || v === undefined ? 0 : Math.min(1, Math.abs(v) / CAP[win]);
    const tone = v > 0 ? "up" : v < 0 ? "down" : "flat";
    return `<a class="mtile ${tone}" href="#/company/${esc(x.symbol)}" style="--k:${(0.12 + k * 0.7).toFixed(2)};--i:${i}"
        data-tip="${esc(x.name)}|${esc(indian(x.last, 2))}|${esc(shortDate(x.date))}">
      <b>${esc(x.symbol)}</b>${move(v, { nd: 1 })}</a>`;
  };
  map.addEventListener("pointermove", (e) => {
    const t = e.target.closest(".mtile");
    if (!t) { hideTip(); return; }
    const [name, last, date] = t.dataset.tip.split("|");
    showTip(`<b>${esc(name)}</b><div class="row"><span>Close ${esc(date)}</span><b class="num">₹${esc(last)}</b></div>`, e.clientX, e.clientY);
  });
  map.addEventListener("pointerleave", hideTip);

  const paintCards = () => $$(".co-card", grid).forEach((card) => {
    const p = px[card.dataset.sym];
    const slot = $(".co-mv", card);
    if (slot) slot.innerHTML = `${move(p?.chg[win])}<span class="faint"> ${esc(win)}</span>`;
  });

  // ------------------------------------------------------------------------------------- filter, sort, FLIP --
  let seg = "", q = "", sort = "";
  const key = {
    up: (c) => -(px[c.dataset.sym]?.chg[win] ?? -1e9), down: (c) => (px[c.dataset.sym]?.chg[win] ?? 1e9),
    rev: (c) => -(stats[c.dataset.sym]?.rev ?? -1e18), growth: (c) => -(stats[c.dataset.sym]?.growth ?? -1e9),
    margin: (c) => -(stats[c.dataset.sym]?.margin ?? -1e9), name: (c) => c.dataset.key, "": (c) => Number(c.dataset.order),
  };
  const flip = (mutate) => {
    const cards = $$(".co-card", grid);
    const first = new Map(cards.map((el) => [el, el.getBoundingClientRect()]));
    mutate();
    if (REDUCED) return;
    cards.forEach((el) => {
      if (el.classList.contains("hide")) return;
      const f = first.get(el), l = el.getBoundingClientRect();
      const dx = f.left - l.left, dy = f.top - l.top;
      if (f.width === 0) { el.animate([{ opacity: 0, transform: "scale(.92)" }, { opacity: 1, transform: "none" }], { duration: 420, easing: "cubic-bezier(.16,1,.3,1)" }); return; }
      if (dx || dy) el.animate([{ transform: `translate(${dx}px,${dy}px)` }, { transform: "none" }], { duration: 650, easing: "cubic-bezier(.16,1,.3,1)" });
    });
  };
  const reorder = () => flip(() => {
    const f = key[sort];
    const cards = $$(".co-card", grid).sort((a, b) => { const x = f(a), y = f(b); return x < y ? -1 : x > y ? 1 : 0; });
    grid.append(...cards);
  });
  const apply = () => flip(() => {
    let n = 0;
    $$(".co-card", grid).forEach((card) => {
      const show = (!seg || card.dataset.seg === seg) && (!q || card.dataset.key.includes(q));
      card.classList.toggle("hide", !show);
      if (show) n++;
    });
    $("#count", page).textContent = `${n} of ${cos.length} companies` + (stats._period ? ` · figures for ${stats._period}, revenue in ₹ crore` : "");
  });
  segmented($("#seg", page), (v) => { seg = v; apply(); });
  $("#find", page).addEventListener("input", (e) => { q = e.target.value.trim().toLowerCase(); apply(); });
  $("#sort", page).addEventListener("change", (e) => { sort = e.target.value; reorder(); });
  drawMap();
  paintCards();
  apply();
  return () => { hideTip(); globe.stop(); };
}
