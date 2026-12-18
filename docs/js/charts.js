// Small SVG chart kit: grouped bars, lines, diverging bars, scatter, ring. Every chart animates in, has a hover
// tooltip, a legend for >= 2 series, and a table view (dataviz rules: thin marks, recessive grid, one y axis).
import { esc, showTip, hideTip, h, icon, REDUCED } from "./lib.js";

const W = 640;   // default drawing width; full-width charts pass their real pixel width so text keeps its size

function niceTicks(min, max, n = 5) {
  if (min === max) { max = min + 1; }
  const span = max - min, step0 = span / n, mag = Math.pow(10, Math.floor(Math.log10(step0)));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => span / s <= n) || 10 * mag;
  const lo = Math.floor(min / step) * step, hi = Math.ceil(max / step) * step;
  const out = [];
  for (let v = lo; v <= hi + step / 2; v += step) out.push(Number(v.toFixed(10)));
  return out;
}
const compact = (v) => {
  const a = Math.abs(v);
  if (a >= 1e5) return `${(v / 1e5).toFixed(a >= 1e6 ? 0 : 1)}L`;
  if (a >= 1e3) return `${(v / 1e3).toFixed(a >= 1e4 ? 0 : 1)}k`;
  return Number.isInteger(v) ? String(v) : v.toFixed(1);
};

/** Wraps a chart in a card with title, legend and a chart/table toggle. */
export function chartCard({ title, legend = [], svg, table, note = "" }) {
  const el = h(`<div class="card">
    <div class="card-title"><span class="grow">${title}</span>
      <button class="icon-btn sm tbl-toggle" title="Show as a table" aria-label="Show as a table">${icon("table", 15)}</button></div>
    ${legend.length > 1 ? `<div class="legend">${legend.map((l) => `<span><i class="${l.line ? "ln" : ""}" style="background:${l.color}"></i>${esc(l.label)}</span>`).join("")}</div>` : ""}
    <div class="c-body">${svg}</div>
    <div class="c-table" hidden>${table}</div>
    ${note ? `<div class="faint" style="font-size:12px;margin-top:8px">${note}</div>` : ""}
  </div>`);
  const btn = el.querySelector(".tbl-toggle");
  btn.addEventListener("click", () => {
    const tbl = el.querySelector(".c-table"), body = el.querySelector(".c-body");
    const showTable = tbl.hidden;
    tbl.hidden = !showTable; body.hidden = showTable;
    btn.innerHTML = icon(showTable ? "chart" : "table", 15);
    btn.title = showTable ? "Show as a chart" : "Show as a table";
  });
  return el;
}
export function tableHtml(head, rows) {
  return `<div class="table-wrap"><table class="t"><thead><tr>${head.map((x, i) => `<th class="${i ? "r" : ""}">${esc(x)}</th>`).join("")}</tr></thead>
    <tbody>${rows.map((r) => `<tr>${r.map((x, i) => `<td class="${i ? "r" : ""}">${esc(x)}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;
}

function frame(yTicks, y, x0, x1, fmtY) {
  return yTicks.map((t) => `<line class="${t === 0 ? "zero" : "gridline"}" x1="${x0}" x2="${x1}" y1="${y(t)}" y2="${y(t)}"/>
    <text x="${x0 - 8}" y="${y(t) + 4}" text-anchor="end">${esc(fmtY(t))}</text>`).join("");
}

/** Grouped vertical bars. series: [{label, color, values: [..]}], categories: [..] */
export function groupedBars({ categories, series, height = 260, width = W, fmtY = compact, fmtV = String }) {
  const W = width, H = height, m = { t: 12, r: 8, b: 28, l: 48 };
  const all = series.flatMap((s) => s.values).filter((v) => v !== null && v !== undefined);
  const ticks = niceTicks(Math.min(0, ...all), Math.max(0, ...all));
  const lo = ticks[0], hi = ticks[ticks.length - 1];
  const y = (v) => m.t + (H - m.t - m.b) * (1 - (v - lo) / (hi - lo));
  const band = (W - m.l - m.r) / categories.length, gap = 2;
  const bw = Math.min(26, (band * 0.7 - gap * (series.length - 1)) / series.length);
  let bars = "";
  categories.forEach((c, i) => {
    const cx = m.l + band * i + band / 2, start = cx - (bw * series.length + gap * (series.length - 1)) / 2;
    series.forEach((s, j) => {
      const v = s.values[i];
      if (v === null || v === undefined) return;
      const x = start + j * (bw + gap), y0 = y(0), y1 = y(v), top = Math.min(y0, y1), hh = Math.max(1, Math.abs(y1 - y0));
      const r = Math.min(4, bw / 2, hh);
      const path = v >= 0
        ? `M${x},${y0}V${top + r}Q${x},${top} ${x + r},${top}H${x + bw - r}Q${x + bw},${top} ${x + bw},${top + r}V${y0}Z`
        : `M${x},${y0}V${top + hh - r}Q${x},${top + hh} ${x + r},${top + hh}H${x + bw - r}Q${x + bw},${top + hh} ${x + bw},${top + hh - r}V${y0}Z`;
      bars += `<path class="bar grow" style="animation-delay:${(i * series.length + j) * 40}ms;${v < 0 ? "transform-origin:top" : ""}" d="${path}" fill="${s.color}"
        data-tip="${esc(`<b>${esc(c)}</b><div class="row"><span><i class='seg-dot' style='background:${s.color}'></i>${esc(s.label)}</span><b>${esc(fmtV(v))}</b></div>`)}"/>`;
    });
  });
  const labels = categories.map((c, i) => `<text x="${m.l + band * i + band / 2}" y="${H - 8}" text-anchor="middle">${esc(c)}</text>`).join("");
  return wire(`<svg class="chart" viewBox="0 0 ${W} ${H}" role="img">${frame(ticks, y, m.l, W - m.r, fmtY)}${bars}${labels}</svg>`);
}

/** Lines over shared x categories, with a crosshair tooltip. series: [{label, color, values}] */
export function lines({ categories, series, height = 260, width = W, fmtY = compact, fmtV = String, fmtX = String, endLabels = true, area = false }) {
  const W = width, H = height, m = { t: 14, r: endLabels ? 92 : 12, b: 28, l: 48 };
  const all = series.flatMap((s) => s.values).filter((v) => v !== null && v !== undefined);
  const ticks = niceTicks(Math.min(...all), Math.max(...all));
  const lo = ticks[0], hi = ticks[ticks.length - 1];
  const x = (i) => m.l + (categories.length === 1 ? 0 : (W - m.l - m.r) * i / (categories.length - 1));
  const y = (v) => m.t + (H - m.t - m.b) * (1 - (v - lo) / (hi - lo));
  let marks = "", ends = "";
  series.forEach((s, j) => {
    const pts = s.values.map((v, i) => (v === null || v === undefined ? null : [x(i), y(v)]));
    const d = pts.reduce((acc, p, i) => (p ? acc + `${acc && pts[i - 1] ? "L" : "M"}${p[0].toFixed(1)},${p[1].toFixed(1)}` : acc), "");
    const len = 3000;
    if (area && d) {
      const first = pts.find(Boolean), last = [...pts].reverse().find(Boolean);
      marks += `<path class="area" d="${d}L${last[0]},${y(lo)}L${first[0]},${y(lo)}Z" fill="${s.color}"/>`;
    }
    marks += `<path class="line draw" style="--len:${len};animation-delay:${j * 200}ms" d="${d}" stroke="${s.color}"/>`;
    if (categories.length <= 16) {
      pts.forEach((p, i) => { if (p) marks += `<circle class="pt" style="animation-delay:${600 + i * 40}ms" cx="${p[0]}" cy="${p[1]}" r="4" fill="${s.color}"/>`; });
    }
    const last = [...pts].reverse().find(Boolean);
    if (endLabels && last) ends += `<text class="lbl" x="${last[0] + 10}" y="${last[1] + 4}" style="fill:${s.color}">${esc(s.label)}</text>`;
  });
  const slots = Math.max(2, Math.floor((W - m.l - m.r) / 96));     // about one label per 96 px
  const every = Math.max(1, Math.ceil(categories.length / slots));
  const last = categories.length - 1;
  const labels = categories.map((c, i) => ((i % every === 0 && last - i >= every * 0.6) || i === last)
    ? `<text x="${x(i)}" y="${H - 8}" text-anchor="${i === last && categories.length > 2 ? "end" : "middle"}">${esc(fmtX(c))}</text>` : "").join("");
  const data = esc(JSON.stringify({ c: categories, s: series.map((s) => ({ l: s.label, c: s.color, v: s.values })) }));
  const svg = `<svg class="chart" viewBox="0 0 ${W} ${H}" role="img" data-lines="${data}" data-x0="${m.l}" data-x1="${W - m.r}">
    ${frame(ticks, y, m.l, W - m.r, fmtY)}${marks}${ends}${labels}
    <line class="crosshair" x1="0" x2="0" y1="${m.t}" y2="${H - m.b}"/>
    <rect class="hit" x="${m.l}" y="${m.t}" width="${W - m.l - m.r}" height="${H - m.t - m.b}"/></svg>`;
  return { svg, wire: (root) => wireLines(root, fmtV) };
}

/** Horizontal diverging bars (polarity). rows: [{label, value}] */
export function divergingBars({ rows, height, width = W, fmtV = String, pos = "var(--seg-it)", neg = "var(--seg-ai)" }) {
  const W = width, H = height || rows.length * 30 + 30, m = { t: 6, r: 60, b: 22, l: 92 };
  const vals = rows.map((r) => r.value);
  const ticks = niceTicks(Math.min(0, ...vals), Math.max(0, ...vals), 4);
  const lo = ticks[0], hi = ticks[ticks.length - 1];
  const x = (v) => m.l + (W - m.l - m.r) * (v - lo) / (hi - lo);
  const bh = 16;
  let out = ticks.map((t) => `<line class="${t === 0 ? "zero" : "gridline"}" x1="${x(t)}" x2="${x(t)}" y1="${m.t}" y2="${H - m.b}"/>
    <text x="${x(t)}" y="${H - 6}" text-anchor="middle">${esc(fmtV(t))}</text>`).join("");
  rows.forEach((r, i) => {
    const yy = m.t + 6 + i * 30, x0 = x(0), x1 = x(r.value), left = Math.min(x0, x1), w = Math.max(1, Math.abs(x1 - x0));
    const c = r.value >= 0 ? pos : neg;
    out += `<text class="lbl" x="${m.l - 10}" y="${yy + 12}" text-anchor="end">${esc(r.label)}</text>
      <rect class="bar grow-x" style="animation-delay:${i * 50}ms;${r.value < 0 ? "transform-origin:right" : ""}" x="${left}" y="${yy}" width="${w}" height="${bh}" rx="4" fill="${c}"
        data-tip="${esc(`<b>${esc(r.label)}</b><div class="row"><span>${esc(r.tipLabel || "value")}</span><b>${esc(fmtV(r.value))}</b></div>${r.tipExtra || ""}`)}"/>
      ${valueLabel(r, x0, x1, yy, m, W, fmtV)}`;
  });
  return wire(`<svg class="chart" viewBox="0 0 ${W} ${H}" role="img">${out}</svg>`);
}

// Value label beside a diverging bar, or inside its end when there is no room outside.
function valueLabel(r, x0, x1, yy, m, W, fmtV) {
  const txt = esc(fmtV(r.value)), need = 7 * txt.length + 10;
  const room = r.value >= 0 ? W - m.r + 50 - x1 : x1 - m.l;
  if (room >= need) return `<text x="${r.value >= 0 ? x1 + 6 : x1 - 6}" y="${yy + 12}" text-anchor="${r.value >= 0 ? "start" : "end"}" class="lbl">${txt}</text>`;
  return `<text x="${r.value >= 0 ? x1 - 6 : x1 + 6}" y="${yy + 12}" text-anchor="${r.value >= 0 ? "end" : "start"}" class="lbl on-bar">${txt}</text>`;
}

/** Bubble scatter. points: [{x, y, r, color, label, showLabel, tip}] */
export function scatter({ points, xLabel, yLabel, height = 420, medians = true, fmtX = (v) => `${v}%`, fmtY = (v) => `${v}%` }) {
  const H = height, w = 1000, m = { t: 16, r: 24, b: 46, l: 64 };
  const xs = points.map((p) => p.x), ys = points.map((p) => p.y);
  const xt = niceTicks(Math.min(...xs), Math.max(...xs), 7), yt = niceTicks(Math.min(...ys), Math.max(...ys), 6);
  const x = (v) => m.l + (w - m.l - m.r) * (v - xt[0]) / (xt[xt.length - 1] - xt[0]);
  const y = (v) => m.t + (H - m.t - m.b) * (1 - (v - yt[0]) / (yt[yt.length - 1] - yt[0]));
  const med = (a) => { const s = [...a].sort((p, q) => p - q), k = s.length >> 1; return s.length % 2 ? s[k] : (s[k - 1] + s[k]) / 2; };
  let g = xt.map((t) => `<line class="${t === 0 ? "zero" : "gridline"}" x1="${x(t)}" x2="${x(t)}" y1="${m.t}" y2="${H - m.b}"/><text x="${x(t)}" y="${H - m.b + 18}" text-anchor="middle">${esc(fmtX(t))}</text>`).join("");
  g += yt.map((t) => `<line class="${t === 0 ? "zero" : "gridline"}" x1="${m.l}" x2="${w - m.r}" y1="${y(t)}" y2="${y(t)}"/><text x="${m.l - 10}" y="${y(t) + 4}" text-anchor="end">${esc(fmtY(t))}</text>`).join("");
  g += `<text class="lbl" x="${(m.l + w - m.r) / 2}" y="${H - 6}" text-anchor="middle">${esc(xLabel)}</text>
        <text class="lbl" transform="translate(16 ${(m.t + H - m.b) / 2}) rotate(-90)" text-anchor="middle">${esc(yLabel)}</text>`;
  if (medians && points.length > 2) {
    const mx = med(xs), my = med(ys);
    g += `<line x1="${x(mx)}" x2="${x(mx)}" y1="${m.t}" y2="${H - m.b}" stroke="var(--axis)" stroke-dasharray="4 5"/>
          <line x1="${m.l}" x2="${w - m.r}" y1="${y(my)}" y2="${y(my)}" stroke="var(--axis)" stroke-dasharray="4 5"/>
          <text x="${w - m.r - 4}" y="${y(my) - 6}" text-anchor="end">median</text>`;
  }
  const sorted = [...points].sort((a, b) => b.r - a.r);         // big first, so small dots stay on top
  const placed = [];                                             // label boxes already drawn: skip any that would overlap
  const labelled = new Set();
  [...points].filter((p) => p.showLabel).sort((a, b) => (b.priority || b.r) - (a.priority || a.r)).forEach((p) => {
    const cx = x(p.x), cy = y(p.y) - p.r - 10, half = 3.6 * p.label.length + 4;
    const box = [cx - half, cy - 9, cx + half, cy + 5];
    if (placed.some((q) => box[0] < q[2] && box[2] > q[0] && box[1] < q[3] && box[3] > q[1])) return;
    placed.push(box); labelled.add(p);
  });
  g += sorted.map((p, i) => `<g class="dot-g" style="transform:translate(${x(p.x)}px,${y(p.y)}px);transition:transform .8s var(--ease)">
      <circle class="pt" style="animation-delay:${200 + i * 30}ms" r="${p.r}" fill="${p.color}" fill-opacity="0.85" stroke="var(--surface-1)" stroke-width="2" data-tip="${esc(p.tip)}"/></g>`).join("");
  // labels after every dot, so no bubble covers a name; a halo in the surface colour keeps them readable
  g += sorted.filter((p) => labelled.has(p)).map((p, i) => `<text class="lbl halo" x="${x(p.x)}" y="${y(p.y) - p.r - 6}" text-anchor="middle"
      style="animation:fade .6s ${600 + i * 30}ms both;pointer-events:none">${esc(p.label)}</text>`).join("");
  return wire(`<svg class="chart" viewBox="0 0 ${w} ${H}" role="img">${g}</svg>`);
}

/** Circular progress ring. */
export function ring(frac, { size = 132, stroke = 12, color = "var(--good)", center = "", sub = "" } = {}) {
  const r = (size - stroke) / 2, c = 2 * Math.PI * r;
  const el = h(`<div class="ring-wrap" style="width:${size}px;height:${size}px">
    <svg width="${size}" height="${size}"><circle class="ring-bg" cx="${size / 2}" cy="${size / 2}" r="${r}" stroke-width="${stroke}"/>
      <circle class="ring-fg" cx="${size / 2}" cy="${size / 2}" r="${r}" stroke-width="${stroke}" stroke="${color}" stroke-dasharray="${c}" stroke-dashoffset="${c}"/></svg>
    <div class="ring-center"><b>${center}</b><span>${sub}</span></div></div>`);
  const fg = el.querySelector(".ring-fg");
  requestAnimationFrame(() => requestAnimationFrame(() => { fg.style.strokeDashoffset = String(c * (1 - Math.max(0, Math.min(1, frac)))); }));
  if (REDUCED) fg.style.strokeDashoffset = String(c * (1 - frac));
  return el;
}

// ------------------------------------------------------------------------------------------------ wiring --
function wire(svg) { return { svg, wire: (root) => wireTips(root) }; }
export function wireTips(root) {
  root.querySelectorAll("[data-tip]").forEach((el) => {
    el.addEventListener("pointermove", (e) => showTip(el.dataset.tip, e.clientX, e.clientY));
    el.addEventListener("pointerleave", hideTip);
  });
}
function wireLines(root, fmtV) {
  wireTips(root);
  root.querySelectorAll("svg[data-lines]").forEach((svg) => {
    const d = JSON.parse(svg.dataset.lines), x0 = Number(svg.dataset.x0), x1 = Number(svg.dataset.x1);
    const hit = svg.querySelector(".hit"), cross = svg.querySelector(".crosshair");
    hit.addEventListener("pointermove", (e) => {
      const pt = svg.createSVGPoint(); pt.x = e.clientX; pt.y = e.clientY;
      const p = pt.matrixTransform(svg.getScreenCTM().inverse());
      const n = d.c.length, i = Math.max(0, Math.min(n - 1, Math.round((p.x - x0) / ((x1 - x0) / Math.max(1, n - 1)))));
      const cx = x0 + (n === 1 ? 0 : (x1 - x0) * i / (n - 1));
      cross.setAttribute("x1", cx); cross.setAttribute("x2", cx); cross.style.opacity = 1;
      showTip(`<b>${esc(d.c[i])}</b>` + d.s.map((s) => `<div class="row"><span><i class="seg-dot" style="background:${s.c}"></i>${esc(s.l)}</span><b>${esc(s.v[i] === null ? "n/a" : fmtV(s.v[i]))}</b></div>`).join(""), e.clientX, e.clientY);
    });
    hit.addEventListener("pointerleave", () => { cross.style.opacity = 0; hideTip(); });
  });
}
