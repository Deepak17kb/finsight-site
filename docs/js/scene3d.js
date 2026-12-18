// Small 3D scenes drawn on <canvas> with no library: a wave field behind the Overview hero, a 3D market skyline
// (one bar per company, height = price move, bars below the glass floor fell) and a sphere of the 26 companies.
// Every number shown comes from the API payload passed in; this file only projects and draws. Scenes pause when
// off screen or in a hidden tab, and stand still when the visitor prefers reduced motion.
import { esc, showTip, hideTip, REDUCED, SEG } from "./lib.js";
import { move, WINDOW_LABEL } from "./market.js";

// ------------------------------------------------------------------------------------------------ helpers --
const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
function rgb(hex) {
  const h = String(hex).replace("#", "");
  const f = h.length === 3 ? h.split("").map((c) => c + c).join("") : h.padEnd(6, "0");
  return [parseInt(f.slice(0, 2), 16), parseInt(f.slice(2, 4), 16), parseInt(f.slice(4, 6), 16)];
}
const rgba = ([r, g, b], a = 1) => `rgba(${r | 0},${g | 0},${b | 0},${a})`;
const shade = (c, k) => c.map((v) => Math.max(0, Math.min(255, v * k)));
const segVar = (seg) => (SEG[seg] || "var(--text-3)").replace(/^var\((--[\w-]+)\)$/, "$1");
const easeOut = (t) => 1 - (1 - t) ** 3;

// One animation loop per scene: runs only while the canvas is on screen and the tab is visible.
function loop(canvas, frame, fps = 60) {
  let raf = 0, visible = true, onScreen = true, last = performance.now();
  const gap = 1000 / fps - 2;                       // a little slack so 60 fps on a 60 Hz screen never skips
  const tick = (now) => {
    raf = 0;
    if (now - last >= gap) {
      const dt = Math.min(64, now - last); last = now;
      frame(dt, now);
    }
    if (visible && onScreen && !REDUCED) raf = requestAnimationFrame(tick);
  };
  const start = () => { if (!raf) { last = performance.now(); raf = requestAnimationFrame(tick); } };
  const io = new IntersectionObserver(([e]) => { onScreen = e.isIntersecting; if (onScreen) start(); });
  io.observe(canvas);
  const vis = () => { visible = document.visibilityState === "visible"; if (visible) start(); };
  document.addEventListener("visibilitychange", vis);
  start();
  return {
    kick: start,                                    // draw again (used when motion is reduced and something changed)
    stop() { cancelAnimationFrame(raf); io.disconnect(); document.removeEventListener("visibilitychange", vis); },
  };
}

// Canvas sized to its box at device pixel ratio; calls back on resize.
function fit(canvas, onResize, maxDpr = 2) {
  const ctx = canvas.getContext("2d");
  const size = { w: 0, h: 0 };
  const apply = () => {
    const r = canvas.getBoundingClientRect(), dpr = Math.min(maxDpr, devicePixelRatio || 1);
    size.w = Math.max(1, r.width); size.h = Math.max(1, r.height);
    canvas.width = Math.round(size.w * dpr); canvas.height = Math.round(size.h * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    onResize?.(size);
  };
  const ro = new ResizeObserver(apply);
  ro.observe(canvas);
  apply();
  return { ctx, size, stop: () => ro.disconnect() };
}

// Re-read colours when the theme or accent changes.
function onThemeChange(fn) {
  const mo = new MutationObserver(fn);
  mo.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme", "data-accent"] });
  return () => mo.disconnect();
}

// Orbit camera: yaw about the vertical axis, then pitch; the camera sits at z = -D looking along +z.
function camera() {
  const cam = { yaw: -0.62, pitch: 0.5, D: 26, scale: 30, cx: 0, cy: 0 };
  cam.project = ([x, y, z]) => {
    const cy = Math.cos(cam.yaw), sy = Math.sin(cam.yaw), cp = Math.cos(cam.pitch), sp = Math.sin(cam.pitch);
    const x1 = x * cy - z * sy, z1 = x * sy + z * cy;
    const y2 = y * cp + z1 * sp, z2 = -y * sp + z1 * cp;
    const p = cam.D / (cam.D + z2);
    return [cam.cx + x1 * cam.scale * p, cam.cy - y2 * cam.scale * p, z2, [x1, y2, z2]];
  };
  cam.rotate = ([x, y, z]) => {                      // direction only (for normals)
    const cy = Math.cos(cam.yaw), sy = Math.sin(cam.yaw), cp = Math.cos(cam.pitch), sp = Math.sin(cam.pitch);
    const x1 = x * cy - z * sy, z1 = x * sy + z * cy;
    return [x1, y * cp + z1 * sp, -y * sp + z1 * cp];
  };
  return cam;
}

// Drag to orbit (horizontal drags only on touch, so the page still scrolls vertically).
function orbit(canvas, cam, { onMove, minPitch = 0.12, maxPitch = 1.25 } = {}) {
  let drag = null;
  const down = (e) => { drag = { x: e.clientX, y: e.clientY, yaw: cam.yaw, pitch: cam.pitch, moved: false }; canvas.setPointerCapture(e.pointerId); };
  const moveH = (e) => {
    if (!drag) return;
    const dx = e.clientX - drag.x, dy = e.clientY - drag.y;
    if (Math.abs(dx) + Math.abs(dy) > 3) drag.moved = true;
    cam.yaw = drag.yaw + dx * 0.008;
    cam.pitch = Math.max(minPitch, Math.min(maxPitch, drag.pitch + dy * 0.006));
    onMove?.();
  };
  const up = () => { setTimeout(() => (drag = null), 0); };
  canvas.addEventListener("pointerdown", down);
  canvas.addEventListener("pointermove", moveH);
  canvas.addEventListener("pointerup", up);
  canvas.addEventListener("pointercancel", up);
  return { dragging: () => Boolean(drag), moved: () => Boolean(drag?.moved) };
}

function inPoly(x, y, pts) {
  let inside = false;
  for (let i = 0, j = pts.length - 1; i < pts.length; j = i++) {
    const [xi, yi] = pts[i], [xj, yj] = pts[j];
    if ((yi > y) !== (yj > y) && x < ((xj - xi) * (y - yi)) / (yj - yi) + xi) inside = !inside;
  }
  return inside;
}

// ---------------------------------------------------------------------------------------- wave field --
// A field of points rolling like a slow swell, tinted with the accent; the pointer raises a soft bump.
export function waveField(canvas) {
  const { ctx, size, stop: unfit } = fit(canvas, null, 1);
  const NX = 56, NZ = 28;
  let col, col2, dotStyle, lineStyle, t = 0;
  const paint = () => {                             // per-row colour strings, built once per theme
    col = rgb(css("--accent")); col2 = rgb(css("--seg-fin") || "#00a888");
    dotStyle = Array.from({ length: NZ }, (_, iz) => rgba(iz % 3 === 0 ? col2 : col, 0.12 + (1 - iz / NZ) * 0.5));
    lineStyle = Array.from({ length: NZ }, (_, iz) => rgba(col, 0.025 + (1 - iz / NZ) * 0.09));
  };
  paint();
  const unTheme = onThemeChange(() => { paint(); run.kick(); });
  const ptr = { x: 0.5, y: 0.6, k: 0 };
  const host = canvas.parentElement;
  const pm = (e) => { const r = canvas.getBoundingClientRect(); ptr.x = (e.clientX - r.left) / r.width; ptr.y = (e.clientY - r.top) / r.height; ptr.k = 1; };
  const pl = () => { ptr.k = 0; };
  host.addEventListener("pointermove", pm);
  host.addEventListener("pointerleave", pl);
  let bump = 0;
  const draw = (dt) => {
    t += dt * 0.00042;
    bump += (ptr.k - bump) * 0.05;
    const { w, h } = size;
    ctx.clearRect(0, 0, w, h);
    const horizon = h * 0.30, F = h * 0.95;
    for (let iz = NZ - 1; iz >= 0; iz--) {
      const z = 1.2 + iz * 0.32;
      const depth = 1 - iz / NZ;
      ctx.beginPath();
      for (let ix = 0; ix < NX; ix++) {
        const x = (ix / (NX - 1) - 0.5) * 16;
        const sx0 = w / 2 + (x * F) / (z * 7);
        const u = sx0 / w;
        let y = Math.sin(x * 0.55 + t * 2.1) * 0.42 + Math.cos(z * 0.9 - t * 1.6 + x * 0.12) * 0.36;
        const dx = u - ptr.x, dz = depth - (1 - ptr.y);
        y += bump * 1.1 * Math.exp(-(dx * dx * 26 + dz * dz * 9));
        const sy = horizon + ((2.2 - y) * F) / (z * 3.2);
        if (ix) ctx.lineTo(sx0, sy); else ctx.moveTo(sx0, sy);
        if (ix % 2 === 0) {
          const r = 0.5 + depth * 1.5;
          ctx.fillStyle = dotStyle[iz];
          ctx.fillRect(sx0 - r / 2, sy - r / 2, r, r);
        }
      }
      ctx.strokeStyle = lineStyle[iz];
      ctx.lineWidth = 1;
      ctx.stroke();
    }
  };
  const run = loop(canvas, draw, 30);
  draw(0);
  return () => { run.stop(); unfit(); unTheme(); host.removeEventListener("pointermove", pm); host.removeEventListener("pointerleave", pl); };
}

// -------------------------------------------------------------------------------------- market skyline --
// One bar per company on a glass floor, rows by segment, companies in a fixed (alphabetical) place so only heights
// change when the window changes. Height is the price move over the window: bars above the floor rose, bars below
// fell, so the sign never depends on colour. Colour is the segment. Drag to turn it; hover for the figures; click to
// open the company. The movers and breadth cards show the same data in 2D.
export function skyline(canvas, mkt, { onPick, window: win0 = "1D" } = {}) {
  const segs = Object.keys(SEG);
  const rows = segs.map((s) => mkt.companies.filter((c) => c.segment === s).sort((a, b) => a.symbol.localeCompare(b.symbol)));
  const COLW = 1.28, ROWD = 2.1, BAR = 0.8, H = 3.3;
  const maxCols = Math.max(...rows.map((r) => r.length));
  const bars = [];
  rows.forEach((row, ri) => row.forEach((c, ci) => {
    bars.push({ c, seg: segs[ri], x: (ci - (row.length - 1) / 2) * COLW, z: (ri - (rows.length - 1) / 2) * ROWD, h: 0, from: 0, to: 0 });
  }));
  const halfX = ((maxCols - 1) / 2) * COLW + 1.1, halfZ = ((rows.length - 1) / 2) * ROWD + 1.25;
  const cam = camera();
  let win = win0, colours = {}, ink = {}, hover = -1, spin = !REDUCED, tween = 0, hits = [], run = null;
  const readColours = () => {
    for (const s of segs) colours[s] = rgb(css(segVar(s)));
    ink = { text: css("--text"), text2: css("--text-2"), text3: css("--text-3"), accent: rgb(css("--accent")), floor: rgb(css("--surface-2")), pill: rgb(css("--surface-1")), grid: rgb(css("--text")), mono: css("--mono") || "monospace" };
  };
  readColours();
  const { ctx, size, stop: unfit } = fit(canvas, (sz) => { cam.cx = sz.w / 2; cam.cy = sz.h * 0.5; cam.scale = Math.min(sz.w / (halfX * 2.5), sz.h / 8.2); run?.kick(); });
  const unTheme = onThemeChange(() => { readColours(); run.kick(); });

  const setWindow = (w) => {
    win = w;
    const vals = bars.map((b) => b.c.chg?.[w]).filter((v) => typeof v === "number");
    const top = Math.max(1e-9, ...vals.map(Math.abs));
    bars.forEach((b) => { b.from = b.h; const v = b.c.chg?.[w]; b.to = typeof v === "number" ? (v / top) * H : 0; b.v = v; });
    tween = REDUCED ? 1 : 0;
    if (REDUCED) bars.forEach((b) => (b.h = b.to));
    labelSet();
    run?.kick();
  };
  let labelled = new Set();
  const labelSet = () => {                           // selective direct labels: the three biggest rises and falls
    const s = bars.filter((b) => typeof b.v === "number").sort((a, b) => b.v - a.v);
    labelled = new Set([...s.slice(0, 3), ...s.slice(-3)]);
  };

  const LIGHT = (() => { const l = [0.45, 0.85, -0.3], n = Math.hypot(...l); return l.map((v) => v / n); })();
  const box = (b) => {
    const x0 = b.x - BAR / 2, x1 = b.x + BAR / 2, z0 = b.z - BAR / 2, z1 = b.z + BAR / 2;
    const ya = Math.min(0, b.h), yb = Math.max(0, b.h) || 0.03;
    const yA = b.h < 0 ? ya : 0, yB = b.h < 0 ? 0 : yb;
    const V = [[x0, yA, z0], [x1, yA, z0], [x1, yA, z1], [x0, yA, z1], [x0, yB, z0], [x1, yB, z0], [x1, yB, z1], [x0, yB, z1]];
    return {
      V,
      faces: [
        { i: [4, 5, 6, 7], n: [0, 1, 0] }, { i: [0, 3, 2, 1], n: [0, -1, 0] },
        { i: [0, 1, 5, 4], n: [0, 0, -1] }, { i: [2, 3, 7, 6], n: [0, 0, 1] },
        { i: [1, 2, 6, 5], n: [1, 0, 0] }, { i: [3, 0, 4, 7], n: [-1, 0, 0] },
      ],
    };
  };

  const drawBar = (b, idx, alpha) => {
    const { V, faces } = box(b);
    const P = V.map(cam.project);
    const base = colours[b.seg] || [128, 128, 128];
    const hot = idx === hover;
    for (const f of faces) {
      const c = f.i.map((k) => P[k][3]);
      const cen = c.reduce((a, p) => [a[0] + p[0] / 4, a[1] + p[1] / 4, a[2] + p[2] / 4], [0, 0, 0]);
      const n = cam.rotate(f.n);
      const toCam = [-cen[0], -cen[1], -cam.D - cen[2]];
      if (n[0] * toCam[0] + n[1] * toCam[1] + n[2] * toCam[2] <= 0) continue;    // back face
      const lit = 0.5 + 0.62 * Math.max(0, f.n[0] * LIGHT[0] + f.n[1] * LIGHT[1] + f.n[2] * LIGHT[2]);
      const pts = f.i.map((k) => [P[k][0], P[k][1]]);
      ctx.beginPath();
      pts.forEach(([x, y], k) => (k ? ctx.lineTo(x, y) : ctx.moveTo(x, y)));
      ctx.closePath();
      ctx.fillStyle = rgba(shade(base, hot ? lit * 1.25 : lit), alpha);
      ctx.fill();
      ctx.strokeStyle = hot ? rgba(ink.accent, 0.95) : rgba(shade(base, 1.35), 0.35 * alpha);
      ctx.lineWidth = hot ? 1.6 : 0.7;
      ctx.stroke();
      hits.push({ idx, pts });
    }
  };

  const floor = () => {
    const corners = [[-halfX, 0, -halfZ], [halfX, 0, -halfZ], [halfX, 0, halfZ], [-halfX, 0, halfZ]].map(cam.project);
    ctx.beginPath();
    corners.forEach(([x, y], k) => (k ? ctx.lineTo(x, y) : ctx.moveTo(x, y)));
    ctx.closePath();
    ctx.fillStyle = rgba(ink.floor, 0.62);
    ctx.fill();
    ctx.strokeStyle = rgba(ink.accent, 0.35);
    ctx.lineWidth = 1;
    ctx.stroke();
    ctx.strokeStyle = rgba(ink.grid, 0.06);
    for (let x = -halfX; x <= halfX + 1e-6; x += COLW / 2) {
      const a = cam.project([x, 0, -halfZ]), b = cam.project([x, 0, halfZ]);
      ctx.beginPath(); ctx.moveTo(a[0], a[1]); ctx.lineTo(b[0], b[1]); ctx.stroke();
    }
    for (let z = -halfZ; z <= halfZ + 1e-6; z += ROWD / 2) {
      const a = cam.project([-halfX, 0, z]), b = cam.project([halfX, 0, z]);
      ctx.beginPath(); ctx.moveTo(a[0], a[1]); ctx.lineTo(b[0], b[1]); ctx.stroke();
    }
  };

  // Text in text inks, kept inside the canvas whatever the camera angle (a dot carries the segment colour).
  const text = (s, p, { colour = ink.text, font = "600 11px", align = "center", dot } = {}) => {
    ctx.font = `${font} ${ink.mono}`;
    ctx.textAlign = "left";
    ctx.textBaseline = "middle";
    const w = ctx.measureText(s).width, pad = dot ? 12 : 0;
    let x = align === "center" ? p[0] - w / 2 : align === "right" ? p[0] - w : p[0];
    x = Math.max(6 + pad, Math.min(size.w - 6 - w, x));
    const y = Math.max(12, Math.min(size.h - 12, p[1]));
    ctx.fillStyle = rgba(ink.pill, 0.82);                // a small backing pill keeps labels legible over bars
    ctx.beginPath();
    ctx.roundRect(x - 5 - pad, y - 9, w + 10 + pad, 18, 9);
    ctx.fill();
    if (dot) { ctx.fillStyle = dot; ctx.beginPath(); ctx.arc(x - 8, y, 3.5, 0, Math.PI * 2); ctx.fill(); }
    ctx.fillStyle = colour;
    ctx.fillText(s, x, y);
  };

  const draw = (dt) => {
    if (spin && hover < 0 && !drag.dragging()) cam.yaw += dt * 0.00011;
    if (tween < 1) { tween = Math.min(1, tween + dt / 750); const k = easeOut(tween); bars.forEach((b) => (b.h = b.from + (b.to - b.from) * k)); }
    const { w, h } = size;
    ctx.clearRect(0, 0, w, h);
    hits = [];
    const order = bars.map((b, i) => [i, cam.project([b.x, b.h / 2, b.z])[2]]).sort((a, b) => b[1] - a[1]);
    const below = order.filter(([i]) => bars[i].h < 0), above = order.filter(([i]) => bars[i].h >= 0);
    below.forEach(([i]) => drawBar(bars[i], i, 0.78));
    floor();
    above.forEach(([i]) => drawBar(bars[i], i, 1));
    rows.forEach((row, ri) => {                      // labels last, so bars never cover them: segment names first
      if (!row.length) return;
      const z = (ri - (rows.length - 1) / 2) * ROWD;
      const p = cam.project([-halfX - 0.2, 0, z]);
      text(segs[ri], p, { colour: ink.text2, font: "500 11px", align: "right", dot: rgba(colours[segs[ri]]) });
    });
    for (const [i] of order) {                        // then the biggest rises and falls, and the bar under the pointer
      const b = bars[i];
      if (!(labelled.has(b) || i === hover)) continue;
      const tip = cam.project([b.x, b.h, b.z]);
      tip[1] += b.h >= 0 ? -16 : 16;                 // just above a rising bar's top, just below a falling bar's end
      text(b.c.symbol, tip, { colour: i === hover ? ink.text : ink.text2, font: i === hover ? "700 11.5px" : "600 10.5px" });
    }
  };

  const drag = orbit(canvas, cam, { onMove: () => run.kick() });
  const pick = (e) => {
    const r = canvas.getBoundingClientRect(), x = e.clientX - r.left, y = e.clientY - r.top;
    for (let k = hits.length - 1; k >= 0; k--) if (inPoly(x, y, hits[k].pts)) return hits[k].idx;
    return -1;
  };
  const tipFor = (b) => `<b>${esc(b.c.name)}</b> <span class="faint">${esc(b.c.symbol)}</span>
    <div style="margin-top:4px">${typeof b.v === "number" ? move(b.v) : '<span class="faint">no price</span>'}
      <span class="faint"> over ${esc(WINDOW_LABEL[win])}</span></div>
    <div class="faint">${esc(b.seg)} · close ₹${esc(b.c.last?.toLocaleString("en-IN") ?? "n/a")}</div>
    <div class="faint" style="margin-top:3px">Click to open</div>`;
  const pm = (e) => {
    if (drag.dragging()) { hideTip(); return; }
    const i = pick(e);
    if (i !== hover) { hover = i; canvas.style.cursor = i >= 0 ? "pointer" : "grab"; run.kick(); }
    if (i >= 0) showTip(tipFor(bars[i]), e.clientX, e.clientY); else hideTip();
  };
  const pl = () => { hover = -1; hideTip(); run.kick(); };
  const click = (e) => { if (drag.moved()) return; const i = pick(e); if (i >= 0) onPick?.(bars[i].c.symbol); };
  canvas.addEventListener("pointermove", pm);
  canvas.addEventListener("pointerleave", pl);
  canvas.addEventListener("click", click);
  canvas.style.cursor = "grab";

  run = loop(canvas, draw);
  setWindow(win);
  const describe = () => {
    const s = bars.filter((b) => typeof b.v === "number").sort((a, b) => b.v - a.v);
    const up = s.filter((b) => b.v > 0).length, dn = s.filter((b) => b.v < 0).length;
    const f = (b) => `${b.c.name} ${b.v > 0 ? "+" : ""}${b.v.toFixed(2)}%`;
    return s.length ? `3D bars of ${s.length} companies' price moves over ${WINDOW_LABEL[win]}: ${up} rose, ${dn} fell. Biggest rise ${f(s[0])}; biggest fall ${f(s.at(-1))}.` : "No prices.";
  };
  return {
    setWindow: (w) => { setWindow(w); canvas.setAttribute("aria-label", describe()); },
    toggleSpin: () => { spin = !spin; run.kick(); return spin; },
    spinning: () => spin,
    reset: () => { cam.yaw = -0.62; cam.pitch = 0.5; run.kick(); },
    nudge: (dy, dp) => { cam.yaw += dy; cam.pitch = Math.max(0.12, Math.min(1.25, cam.pitch + dp)); run.kick(); },
    describe,
    stop() { run.stop(); unfit(); unTheme(); hideTip(); canvas.removeEventListener("pointermove", pm); canvas.removeEventListener("pointerleave", pl); canvas.removeEventListener("click", click); },
  };
}

// ----------------------------------------------------------------------------------------- company sphere --
// The 26 companies as points on a slowly turning sphere, grouped in bands by segment and linked to their nearest
// neighbours in the same segment. Companies with annual reports and call transcripts wear a ring and a label.
export function companySphere(canvas, companies, { onPick } = {}) {
  const segs = Object.keys(SEG);
  const list = segs.flatMap((s) => companies.filter((c) => c.segment === s).sort((a, b) => a.symbol.localeCompare(b.symbol)));
  const N = list.length, GA = Math.PI * (3 - Math.sqrt(5));
  const nodes = list.map((c, i) => {                 // Fibonacci sphere, in segment order, so segments form bands
    const y = 1 - (i / (N - 1)) * 2, r = Math.sqrt(1 - y * y), th = GA * i;
    return { c, p: [Math.cos(th) * r, y, Math.sin(th) * r] };
  });
  const links = [];
  nodes.forEach((a, i) => {
    const near = nodes.map((b, j) => [j, b]).filter(([j, b]) => j !== i && b.c.segment === a.c.segment)
      .map(([j, b]) => [j, Math.hypot(a.p[0] - b.p[0], a.p[1] - b.p[1], a.p[2] - b.p[2])]).sort((x, y) => x[1] - y[1]).slice(0, 2);
    for (const [j] of near) if (!links.some(([p, q]) => (p === j && q === i))) links.push([i, j]);
  });
  const cam = camera();
  cam.pitch = 0.32; cam.yaw = 0; cam.D = 4.2;
  let colours = {}, ink = {}, hover = -1, spin = !REDUCED, proj = [], run = null;
  const readColours = () => { for (const s of segs) colours[s] = rgb(css(segVar(s))); ink = { text: css("--text"), text3: css("--text-3"), accent: rgb(css("--accent")), grid: rgb(css("--text")), mono: css("--mono") || "monospace" }; };
  readColours();
  const { ctx, size, stop: unfit } = fit(canvas, (sz) => { cam.cx = sz.w / 2; cam.cy = sz.h / 2; cam.scale = Math.min(sz.w, sz.h) * 0.4; run?.kick(); });
  const unTheme = onThemeChange(() => { readColours(); run.kick(); });
  const drag = orbit(canvas, cam, { onMove: () => run.kick(), minPitch: -1.2, maxPitch: 1.2 });

  const ring = (lat) => {                            // a latitude circle of the wireframe globe
    ctx.beginPath();
    for (let k = 0; k <= 48; k++) {
      const a = (k / 48) * Math.PI * 2, r = Math.cos(lat);
      const [x, y] = cam.project([Math.cos(a) * r, Math.sin(lat), Math.sin(a) * r]);
      if (k) ctx.lineTo(x, y); else ctx.moveTo(x, y);
    }
    ctx.stroke();
  };
  const meridian = (lon) => {
    ctx.beginPath();
    for (let k = 0; k <= 32; k++) {
      const a = -Math.PI / 2 + (k / 32) * Math.PI;
      const [x, y] = cam.project([Math.cos(a) * Math.cos(lon), Math.sin(a), Math.cos(a) * Math.sin(lon)]);
      if (k) ctx.lineTo(x, y); else ctx.moveTo(x, y);
    }
    ctx.stroke();
  };
  const draw = (dt) => {
    if (spin && hover < 0 && !drag.dragging()) cam.yaw += dt * 0.00018;
    const { w, h } = size;
    ctx.clearRect(0, 0, w, h);
    ctx.lineWidth = 1;
    ctx.strokeStyle = rgba(ink.grid, 0.07);
    for (const lat of [-1.05, -0.55, 0, 0.55, 1.05]) ring(lat);
    for (let k = 0; k < 6; k++) meridian((k / 6) * Math.PI);
    proj = nodes.map((n) => cam.project(n.p));
    const depth = (z) => 1 - (z + 1) / 2.4;          // 1 near, ~0.2 far
    ctx.lineWidth = 1.2;
    for (const [i, j] of links) {
      const a = proj[i], b = proj[j];
      ctx.strokeStyle = rgba(colours[nodes[i].c.segment] || [128, 128, 128], 0.12 + 0.35 * depth((a[2] + b[2]) / 2));
      ctx.beginPath(); ctx.moveTo(a[0], a[1]); ctx.lineTo(b[0], b[1]); ctx.stroke();
    }
    const order = proj.map((p, i) => [i, p[2]]).sort((a, b) => b[1] - a[1]);
    for (const [i] of order) {
      const n = nodes[i], [x, y, z] = proj[i], d = depth(z), col = colours[n.c.segment] || [128, 128, 128];
      const r = (i === hover ? 8 : 5.5) * (0.65 + d * 0.55);
      ctx.fillStyle = rgba(col, 0.35 + d * 0.65);
      ctx.beginPath(); ctx.arc(x, y, r, 0, Math.PI * 2); ctx.fill();
      ctx.strokeStyle = rgba([255, 255, 255], 0.18 * d); ctx.lineWidth = 1; ctx.stroke();
      if (n.c.doc_coverage) {
        ctx.strokeStyle = rgba(ink.accent, 0.4 + d * 0.6); ctx.lineWidth = 1.5;
        ctx.beginPath(); ctx.arc(x, y, r + 4, 0, Math.PI * 2); ctx.stroke();
      }
      if (n.c.doc_coverage || i === hover) {
        ctx.font = `${i === hover ? 700 : 600} 11px ${ink.mono}`;
        ctx.textAlign = "left"; ctx.textBaseline = "middle";
        ctx.fillStyle = i === hover ? ink.text : ink.text3;
        ctx.globalAlpha = 0.45 + d * 0.55;
        ctx.fillText(n.c.symbol, x + r + 8, y);
        ctx.globalAlpha = 1;
      }
    }
  };
  const pick = (e) => {
    const r = canvas.getBoundingClientRect(), x = e.clientX - r.left, y = e.clientY - r.top;
    let best = -1, bd = 14;
    proj.forEach((p, i) => { const d = Math.hypot(p[0] - x, p[1] - y) - (p[2] < 0 ? 2 : 0); if (d < bd) { bd = d; best = i; } });
    return best;
  };
  const pm = (e) => {
    if (drag.dragging()) { hideTip(); return; }
    const i = pick(e);
    if (i !== hover) { hover = i; canvas.style.cursor = i >= 0 ? "pointer" : "grab"; run.kick(); }
    if (i >= 0) {
      const c = nodes[i].c;
      showTip(`<b>${esc(c.name)}</b> <span class="faint">${esc(c.symbol)}</span><div class="faint">${esc(c.segment)}</div>
        <div class="faint">${c.doc_coverage ? "Figures, governance, annual reports and call transcripts" : "Figures, prices and governance"}</div>
        <div class="faint" style="margin-top:3px">Click to open</div>`, e.clientX, e.clientY);
    } else hideTip();
  };
  const pl = () => { hover = -1; hideTip(); run.kick(); };
  const click = (e) => { if (drag.moved()) return; const i = pick(e); if (i >= 0) onPick?.(nodes[i].c.symbol); };
  canvas.addEventListener("pointermove", pm);
  canvas.addEventListener("pointerleave", pl);
  canvas.addEventListener("click", click);
  canvas.style.cursor = "grab";
  run = loop(canvas, draw);
  return {
    toggleSpin: () => { spin = !spin; run.kick(); return spin; },
    stop() { run.stop(); unfit(); unTheme(); hideTip(); canvas.removeEventListener("pointermove", pm); canvas.removeEventListener("pointerleave", pl); canvas.removeEventListener("click", click); },
  };
}
