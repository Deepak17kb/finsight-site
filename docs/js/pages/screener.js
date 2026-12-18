// Screener: a bar race over all 26 companies (rows glide to their new rank when the measure or period changes),
// a growth-vs-margin bubble map whose dots move between periods, and a sortable table.
import { $, $$, api, asOfParam, esc, h, icon, SEG, segmented, fmtUnit, showTip, hideTip, animateCounters } from "../lib.js";
import { scatter, wireTips } from "../charts.js";

const ROW = 32;

export async function render(page) {
  page.innerHTML = `
    <span class="eyebrow">Peer analysis</span>
    <h1 class="title">Screener</h1>
    <p class="lede">Ranks the universe on one measure for one period. Ratios are computed from filed results, using only data
      published by the selected as-of date.</p>
    <div class="toolbar"><div class="segmented" id="metric"></div><select class="select" id="period" aria-label="Period"></select></div>
    <div class="grid g3 stagger" id="tiles"></div>
    <div class="card" style="margin-top:16px">
      <div class="card-title"><span class="grow" id="race-title"></span><span id="segs" style="display:flex;gap:6px;flex-wrap:wrap"></span></div>
      <div class="race" id="race"></div>
    </div>
    <div class="card" style="margin-top:16px"><div class="card-title"><span class="grow">${icon("chart", 15)} Growth vs margin <span class="faint" id="sc-period"></span></span></div>
      <p class="faint" style="margin:-4px 0 8px;font-size:12.5px">Across: revenue growth on a year earlier. Up: operating margin. Size: revenue. Dashed lines are the medians,
        so the top right grows faster and earns more than the typical company here.</p><div id="scatter"></div></div>
    <div class="card" style="margin-top:16px"><div class="card-title">${icon("table", 15)} Every company</div><div id="table"></div>
      <p class="faint" id="note" style="font-size:12px;margin-bottom:0"></p></div>`;

  const base = await api("/screener", asOfParam());
  const metrics = base.metrics;
  let metric = "operating_margin", period = null, hidden = new Set(), data = null, sortKey = "rank", sortDir = 1;

  $("#metric", page).innerHTML = Object.entries(metrics).map(([k, v]) => `<button data-v="${esc(k)}" class="${k === metric ? "active" : ""}">${esc(v)}</button>`).join("");
  segmented($("#metric", page), (v) => { metric = v; load(); });
  $("#period", page).addEventListener("change", (e) => { period = e.target.value; load(); });
  $("#segs", page).innerHTML = Object.entries(SEG).map(([s, c]) => `<button class="seg-toggle" data-seg="${esc(s)}"><i class="seg-dot" style="background:${c}"></i>${esc(s)}</button>`).join("");
  $("#segs", page).addEventListener("click", (e) => {
    const b = e.target.closest("[data-seg]");
    if (!b) return;
    hidden.has(b.dataset.seg) ? hidden.delete(b.dataset.seg) : hidden.add(b.dataset.seg);
    b.classList.toggle("off", hidden.has(b.dataset.seg));
    race();
  });

  const race = () => {
    const box = $("#race", page);
    const rows = data.rows, unit = data.unit;
    const vals = rows.map((r) => r.value);
    const lo = Math.min(0, ...vals), hi = Math.max(0, ...vals), span = hi - lo || 1;
    box.style.height = `${rows.length * ROW + 4}px`;
    let zero = $(".zero-line", box);
    if (!zero) { zero = h('<div class="zero-line"></div>'); box.append(zero); }
    const keep = new Set(rows.map((r) => r.symbol));
    $$(".race-row", box).forEach((el) => { if (!keep.has(el.dataset.sym)) { el.style.opacity = 0; setTimeout(() => el.remove(), 400); } });
    rows.forEach((r, i) => {
      let el = $(`.race-row[data-sym="${CSS.escape(r.symbol)}"]`, box);
      if (!el) {
        el = h(`<div class="race-row" data-sym="${esc(r.symbol)}" style="transform:translateY(${rows.length * ROW}px);opacity:0">
          <div class="nm"><span class="name"></span><span class="rk"></span></div><div class="track"><div class="fill"></div></div><div class="val"></div></div>`);
        box.append(el);
        el.addEventListener("pointermove", (e) => {
          const d = el._r;
          showTip(`<b>${esc(d.name)}</b><div class="row"><span>${esc(data.label)}</span><b>${esc(fmtUnit(d.value, data.unit))}</b></div>
            <div class="row"><span>rank</span><b>${esc(d.rank)} of ${esc(data.rows.length)}</b></div><div class="row"><span>in ${esc(d.segment)}</span><b>#${esc(d.rank_in_segment)} · median ${esc(fmtUnit(d.segment_median, data.unit))}</b></div>`, e.clientX, e.clientY);
        });
        el.addEventListener("pointerleave", hideTip);
      }
      el._r = r;
      // the first row is the best, whichever direction is better for this measure
      requestAnimationFrame(() => { el.style.transform = `translateY(${i * ROW}px)`; el.style.opacity = ""; });
      el.classList.toggle("dim", hidden.has(r.segment));
      $(".name", el).textContent = r.name;
      $(".rk", el).textContent = `#${r.rank}`;
      const fill = $(".fill", el), left = ((Math.min(0, r.value) - lo) / span) * 100, width = (Math.abs(r.value) / span) * 100;
      fill.style.left = `${left}%`;
      fill.style.width = `${Math.max(0.4, width)}%`;
      fill.style.background = SEG[r.segment];
      $(".val", el).textContent = fmtUnit(r.value, unit);
    });
    zero.style.left = `calc(262px + (100% - 262px - 90px) * ${(-lo / span).toFixed(4)})`;
    zero.style.display = lo < 0 ? "" : "none";
  };

  const table = () => {
    const rows = [...data.rows].sort((a, b) => {
      const x = a[sortKey], y = b[sortKey];
      return (typeof x === "string" ? x.localeCompare(y) : (x ?? -Infinity) - (y ?? -Infinity)) * sortDir;
    });
    const cols = [["rank", "Rank", true], ["name", "Company", false], ["segment", "Segment", false], ["value", `${data.label} (${data.unit})`, true],
      ["rank_in_segment", "Rank in segment", true], ["segment_median", `Segment median (${data.unit})`, true]];
    $("#table", page).innerHTML = `<div class="table-wrap" style="max-height:440px"><table class="t"><thead><tr>${cols.map(([k, l, r]) =>
      `<th class="sortable ${r ? "r" : ""}" data-k="${k}">${esc(l)}${sortKey === k ? (sortDir > 0 ? " ▲" : " ▼") : ""}</th>`).join("")}</tr></thead>
      <tbody>${rows.map((r) => `<tr><td class="r">${esc(r.rank)}</td><td><a href="#/company/${esc(r.symbol)}">${esc(r.name)}</a> <span class="faint">${esc(r.symbol)}</span></td>
        <td><i class="seg-dot" style="background:${SEG[r.segment]}"></i> ${esc(r.segment)}</td><td class="r">${esc(fmtUnit(r.value, data.unit))}</td>
        <td class="r">${esc(r.rank_in_segment)}</td><td class="r">${esc(fmtUnit(r.segment_median, data.unit))}</td></tr>`).join("")}</tbody></table></div>`;
    $$("th[data-k]", page).forEach((th) => th.addEventListener("click", () => {
      sortDir = sortKey === th.dataset.k ? -sortDir : 1; sortKey = th.dataset.k; table();
    }));
  };

  const load = async () => {
    const offered = base.periods.filter((p) => metric !== "roe" || p.key.startsWith("annual"));
    if (!offered.some((p) => p.key === period)) period = offered[0]?.key;
    $("#period", page).innerHTML = offered.map((p) => `<option value="${esc(p.key)}" ${p.key === period ? "selected" : ""}>${esc(p.label)}</option>`).join("");
    data = await api("/screener", { metric, period, ...asOfParam() });
    const rows = data.rows, unit = data.unit;
    if (!rows.length) { $("#race", page).innerHTML = '<p class="muted">No company has this measure for this period.</p>'; return; }
    const med = [...rows.map((r) => r.value)].sort((a, b) => a - b), n = med.length, median = n % 2 ? med[n >> 1] : (med[n / 2 - 1] + med[n / 2]) / 2;
    const best = rows[0], worst = rows[rows.length - 1];
    const fmtKind = unit === "%" ? "pct" : unit === "x" ? "plain" : "indian";
    const nd = unit === "INR crore" ? 0 : unit === "x" ? 2 : 1;
    const tile = (label, v, who, color) => `<div class="card kpi big-stat" style="--kpi-c:${color}"><div class="label">${esc(label)}</div>
      <div class="value">${unit === "INR crore" ? "₹" : ""}<span data-count="${v}" data-fmt="${fmtKind}" data-nd="${nd}">0</span>${unit === "x" ? "<small>x</small>" : unit === "INR crore" ? "<small>cr</small>" : ""}</div><div class="foot">${who}</div></div>`;
    $("#tiles", page).innerHTML = tile(data.higher_is_better ? "Best" : "Best (lowest)", best.value, `<a href="#/company/${esc(best.symbol)}">${esc(best.name)}</a>`, SEG[best.segment])
      + tile("Median of all companies", median, `${esc(rows.length)} companies · ${esc(data.period_label)}`, "var(--accent)")
      + tile("Weakest", worst.value, `<a href="#/company/${esc(worst.symbol)}">${esc(worst.name)}</a>`, SEG[worst.segment]);
    animateCounters($("#tiles", page));
    $("#race-title", page).innerHTML = `${icon("screener", 15)} ${esc(data.label)}, ${esc(data.period_label)} <span class="faint">(${esc(unit)}${data.higher_is_better ? "" : ", lower is better"})</span>`;
    race();
    table();
    $("#sc-period", page).textContent = `· ${data.period_label}`;
    const pts = (data.scatter || []).map((p) => ({
      x: p.revenue_growth, y: p.operating_margin, r: 5 + 22 * Math.sqrt(p.revenue_cr / Math.max(...data.scatter.map((q) => q.revenue_cr))),
      color: SEG[p.segment], label: p.symbol, showLabel: false, sym: p.symbol, rev: p.revenue_cr,
      tip: `<b>${esc(p.name)}</b><div class="row"><span>revenue growth</span><b>${esc(p.revenue_growth.toFixed(1))}%</b></div><div class="row"><span>operating margin</span><b>${esc(p.operating_margin.toFixed(1))}%</b></div><div class="row"><span>revenue</span><b>₹${esc(Math.round(p.revenue_cr).toLocaleString("en-IN"))} cr</b></div>`,
    }));
    const label = new Set([...pts].sort((a, b) => b.rev - a.rev).slice(0, 6).map((p) => p.sym));
    for (const k of ["x", "y"]) {
      const s = [...pts].sort((a, b) => a[k] - b[k]);
      if (s.length) { label.add(s[0].sym); label.add(s[s.length - 1].sym); }
    }
    pts.forEach((p) => { p.showLabel = label.has(p.sym); });
    const sc = scatter({ points: pts, xLabel: "Revenue growth, % on a year earlier", yLabel: "Operating margin, %" });
    $("#scatter", page).innerHTML = pts.length ? sc.svg : '<p class="muted">No growth and margin for this period.</p>';
    wireTips($("#scatter", page));
    $("#note", page).textContent = `${data.note} As known on ${data.as_of}.${data.missing?.length ? ` Not ranked (no figure): ${data.missing.join(", ")}.` : ""}`;
  };
  await load();
}
