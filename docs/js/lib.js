// Shared helpers: API access, safe HTML, formatting, icons, motion, tooltip, toasts, drawer, answer rendering.
// Every value that comes from the API is escaped (esc) before it is put into HTML: answers and documents are data.

export const state = {
  asOf: sessionStorage.getItem("finsight-asof") || "",     // "" = today (live data)
  companies: [],
  demo: false,
  turns: [],
};
export const REDUCED = matchMedia("(prefers-reduced-motion: reduce)").matches;
export const SEG = {
  "IT Services": "var(--seg-it)",
  "AI & Engineering": "var(--seg-ai)",
  "Fintech": "var(--seg-fin)",
};
export const REASONS = {
  no_documents: "FinSight has no documents for this company",
  not_in_data: "the data FinSight holds does not answer it",
  future_period: "it asks about a period after the latest reported one",
  speculative: "it asks for advice or a forecast, which FinSight does not give",
  unverified: "no answer could be verified against the data",
};

// ------------------------------------------------------------------------------------------------- API --
// API origin: empty when the API serves these pages; set by <meta name="finsight-api"> when the pages are hosted
// elsewhere (the GitHub Pages copy points it at the hosted demo API).
export const API_BASE = (document.querySelector('meta[name="finsight-api"]')?.content || "").replace(/\/$/, "");
// Ready-made answers (GitHub Pages copy only): read-only GETs computed at publish time by scripts/site_snapshot.py from
// the same demo data and code, so pages open without waiting for the hosted API, which sleeps when idle. Anything
// with an "As of" date, and every question, still goes to the API.
const SNAP_DIR = document.querySelector('meta[name="finsight-snap"]')?.content || "";
const inlineIndex = document.getElementById("finsight-snap-index")?.textContent;   // written into the page at publish
let snapIndex = inlineIndex ? Promise.resolve(new Set(JSON.parse(inlineIndex))) : null;
const snapName = (path, qs) => `${path}${qs ? `?${qs}` : ""}`.replace(/^\//, "").replace(/[^A-Za-z0-9.-]+/g, "_") + ".json";
const snapHas = (name) => (snapIndex ??= fetch(SNAP_DIR + "index.json").then((r) => (r.ok ? r.json() : { files: [] }))
  .then((j) => new Set(j.files)).catch(() => new Set())).then((s) => s.has(name));
export const usesSnapshot = Boolean(SNAP_DIR);
const cache = new Map();
export async function api(path, params = {}, { fresh = false } = {}) {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== null && v !== "") q.set(k, v);
  const url = API_BASE + path + (q.toString() ? `?${q}` : "");
  const name = SNAP_DIR && !q.has("as_of") ? snapName(path, q.toString()) : "";
  if ((!fresh || name) && cache.has(url)) return cache.get(url);      // a ready-made answer never goes stale
  const live = () => fetch(url).then(async (r) => {
    if (!r.ok) {
      let detail = r.statusText;
      try { detail = (await r.json()).detail || detail; } catch { /* not JSON */ }
      throw Object.assign(new Error(detail), { status: r.status });
    }
    return r.json();
  });
  const p = name
    ? snapHas(name).then((has) => (has ? fetch(SNAP_DIR + name).then((r) => (r.ok ? r.json() : live())).catch(live) : live()))
    : live();
  cache.set(url, p);
  p.catch(() => cache.delete(url));
  return p;
}
export const asOfParam = () => (state.asOf ? { as_of: state.asOf } : {});

// ------------------------------------------------------------------------------------------- safe HTML --
const ESC = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
export const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ESC[c]);
export const $ = (sel, root = document) => root.querySelector(sel);
export const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
export function h(html) {
  const t = document.createElement("template");
  t.innerHTML = html.trim();
  return t.content.firstElementChild;
}

// ------------------------------------------------------------------------------------------- formatting --
export function indian(v, nd = 0) {
  if (v === null || v === undefined || Number.isNaN(v)) return "n/a";
  const neg = v < 0;
  const [whole, frac] = Math.abs(v).toFixed(nd).split(".");
  let head = whole.slice(0, -3), tail = whole.slice(-3);
  while (head.length > 2) { tail = head.slice(-2) + "," + tail; head = head.slice(0, -2); }
  const s = (head ? head + "," + tail : tail) + (frac ? "." + frac : "");
  return (neg ? "-" : "") + s;
}
export const pct = (v, nd = 1) => (v === null || v === undefined ? "n/a" : `${v.toFixed(nd)}%`);
export const crore = (v) => (v === null || v === undefined ? "n/a" : `₹${indian(v)} cr`);
export function fmtUnit(v, unit) {
  if (v === null || v === undefined) return "n/a";
  if (unit === "%") return pct(v);
  if (unit === "x") return `${v.toFixed(2)}x`;
  if (unit === "INR crore") return crore(v);
  return String(v);
}
export function docName(citation) {
  const m = /data\/pdfs\/([^/]+)\/(?:results\/)?([^#]+)\.pdf(?:#page=(\d+))?/.exec(citation || "");
  if (!m) return citation || "";
  return `${m[1]} · ${m[2].replace(/_/g, " ")}${m[3] ? `, p.${m[3]}` : ""}`;
}
export const docLink = (path, page) => `${API_BASE}/documents/${path}${page ? `#page=${page}` : ""}`;
export function parseCitation(c) {
  const m = /^(data\/pdfs\/[^#]+\.pdf)(?:#page=(\d+))?$/.exec(c || "");
  return m ? { path: m[1], page: m[2] ? Number(m[2]) : null } : null;
}
export const initials = (sym) => sym.replace(/[^A-Z]/g, "").slice(0, 3) || sym.slice(0, 2);

// ------------------------------------------------------------------------------------------------- icons --
const P = {
  ask: '<path d="M21 12a8 8 0 0 1-11.6 7.1L4 21l1.9-5.4A8 8 0 1 1 21 12z"/><path d="M9 10h6M9 13.5h4"/>',
  companies: '<rect x="3" y="7" width="7" height="14" rx="1.5"/><rect x="14" y="3" width="7" height="18" rx="1.5"/><path d="M6 11h1M6 15h1M17 7h1M17 11h1M17 15h1"/>',
  screener: '<path d="M4 20V10M10 20V4M16 20v-7M22 20H2"/>',
  trust: '<path d="M12 3l8 3v6c0 4.5-3.4 8.3-8 9-4.6-.7-8-4.5-8-9V6l8-3z"/><path d="M8.5 12l2.5 2.5 4.5-5"/>',
  redteam: '<circle cx="12" cy="12" r="8"/><circle cx="12" cy="12" r="4"/><path d="M12 2v3M12 19v3M2 12h3M19 12h3"/>',
  about: '<circle cx="12" cy="12" r="9"/><path d="M12 11v6M12 7.5v.5"/>',
  sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/>',
  moon: '<path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z"/>',
  send: '<path d="M5 12h14M13 6l6 6-6 6"/>',
  check: '<path d="M5 12.5l4.5 4.5L19 7.5"/>',
  x: '<path d="M18 6L6 18M6 6l12 12"/>',
  db: '<ellipse cx="12" cy="5.5" rx="8" ry="2.5"/><path d="M4 5.5v13c0 1.4 3.6 2.5 8 2.5s8-1.1 8-2.5v-13M4 12c0 1.4 3.6 2.5 8 2.5s8-1.1 8-2.5"/>',
  doc: '<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8l-5-5z"/><path d="M14 3v5h5M9 13h6M9 17h4"/>',
  cpu: '<rect x="6" y="6" width="12" height="12" rx="2"/><path d="M9 2v4M15 2v4M9 18v4M15 18v4M2 9h4M2 15h4M18 9h4M18 15h4"/>',
  flag: '<path d="M5 21V4M5 4h11l-2 4 2 4H5"/>',
  arrow: '<path d="M9 6l6 6-6 6"/>',
  up: '<path d="M7 14l5-5 5 5"/>',
  down: '<path d="M7 10l5 5 5-5"/>',
  replay: '<path d="M3 12a9 9 0 1 0 3-6.7L3 8"/><path d="M3 3v5h5"/>',
  copy: '<rect x="9" y="9" width="11" height="11" rx="2"/><path d="M5 15V5a2 2 0 0 1 2-2h8"/>',
  pdf: '<path d="M12 3v12M7 10l5 5 5-5M5 21h14"/>',
  plan: '<path d="M4 6h16M4 12h10M4 18h6"/><circle cx="18" cy="16" r="3"/>',
  pen: '<path d="M4 20l4-1 11-11-3-3L5 16l-1 4z"/><path d="M14 6l3 3"/>',
  shield: '<path d="M12 3l8 3v6c0 4.5-3.4 8.3-8 9-4.6-.7-8-4.5-8-9V6l8-3z"/>',
  spark: '<path d="M12 3v4M12 17v4M3 12h4M17 12h4M6 6l2.5 2.5M15.5 15.5L18 18M6 18l2.5-2.5M15.5 8.5L18 6"/>',
  search: '<circle cx="11" cy="11" r="7"/><path d="M20 20l-3.5-3.5"/>',
  clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  alert: '<path d="M12 3l9.5 17h-19L12 3z"/><path d="M12 10v4M12 17v.5"/>',
  table: '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 10h18M3 15h18M9 4v16"/>',
  chart: '<path d="M4 20V10M10 20V4M16 20v-7"/>',
};
export const icon = (name, size = 18, extra = "") =>
  `<svg width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" ${extra}>${P[name] || ""}</svg>`;

// ------------------------------------------------------------------------------------------------ motion --
export function countUp(el, to, { dur = 700, fmt = (v) => indian(v), delay = 0 } = {}) {
  if (to === null || to === undefined || Number.isNaN(to)) { el.textContent = "n/a"; return; }
  if (REDUCED) { el.textContent = fmt(to); return; }
  if (document.documentElement.dataset.accent === "ledger") { flap(el, fmt(to), delay); return; }
  const start = performance.now() + delay;
  const tick = (now) => {
    const t = Math.min(1, Math.max(0, (now - start) / dur));
    const e = 1 - Math.pow(1 - t, 4);
    el.textContent = fmt(to * e);
    if (t < 1) requestAnimationFrame(tick);
  };
  el.textContent = fmt(0);
  requestAnimationFrame(tick);
}
// Split-flap board (the Ledger style): each digit turns through random digits, left to right, and lands on the final
// value. Separators and symbols stay still. Screen readers get the final text once.
export function flap(el, text, delay = 0) {
  const chars = [...String(text)];
  el.classList.add("flap");
  el.innerHTML = `<span class="sr-only">${esc(text)}</span>` + chars.map((c) =>
    `<span class="fl${/\d/.test(c) ? "" : " sep"}" aria-hidden="true">${esc(c)}</span>`).join("");
  const cells = [...el.querySelectorAll(".fl:not(.sep)")];
  const finals = cells.map((c) => c.textContent);
  const stopAt = cells.map((_, i) => 7 + i * 2 + Math.floor(Math.random() * 3));
  cells.forEach((c) => (c.textContent = String(Math.floor(Math.random() * 10))));
  let frame = 0;
  const step = () => {
    if (!el.isConnected) return;
    frame += 1;
    let live = 0;
    cells.forEach((c, i) => {
      if (frame > stopAt[i]) return;
      live += 1;
      const done = frame === stopAt[i];
      c.textContent = done ? finals[i] : String(Math.floor(Math.random() * 10));
      c.classList.remove("go", "done");
      void c.offsetWidth;                                    // restart the turn animation
      c.classList.add(done ? "done" : "go");
    });
    if (live) setTimeout(step, 55);
  };
  setTimeout(step, 120 + delay);
}
export function animateCounters(root) {
  $$("[data-count]", root).forEach((el, i) => {
    const v = Number(el.dataset.count);
    const nd = Number(el.dataset.nd || 0);
    const kind = el.dataset.fmt || "indian";
    const fmt = kind === "pct" ? (x) => x.toFixed(nd) + "%" : kind === "plain" ? (x) => x.toFixed(nd) : (x) => indian(x, nd);
    countUp(el, v, { fmt, delay: i * 60 });
  });
}
export function stagger(root) {
  [...root.children].forEach((c, i) => c.style.setProperty("--i", i));
}
export function spotlight(root) {
  root.addEventListener("pointermove", (e) => {
    const card = e.target.closest(".spot");
    if (!card) return;
    const r = card.getBoundingClientRect();
    card.style.setProperty("--mx", `${e.clientX - r.left}px`);
    card.style.setProperty("--my", `${e.clientY - r.top}px`);
  });
}
export function transition(fn) {
  // No animated transition for a hidden tab (Chrome aborts it) or when the browser doesn't paint frames.
  if (!document.startViewTransition || REDUCED || document.visibilityState !== "visible") { fn(); return null; }
  let ran = false;
  const once = () => { if (ran) return undefined; ran = true; return fn(); };
  const vt = document.startViewTransition(once);
  vt.ready.catch(() => {});                // a skipped transition rejects `ready`; the update still runs
  vt.updateCallbackDone.catch(() => {});
  setTimeout(() => { if (!ran) { vt.skipTransition(); once(); } }, 600);
  return vt;
}

// ------------------------------------------------------------------------------------------- segmented --
export function segmented(el, onChange) {
  const thumb = h('<span class="thumb"></span>');
  el.prepend(thumb);
  const place = () => {
    const b = $("button.active", el);
    if (!b) return;
    thumb.style.left = `${b.offsetLeft}px`;
    thumb.style.width = `${b.offsetWidth}px`;
    thumb.style.top = `${b.offsetTop}px`;
    thumb.style.height = `${b.offsetHeight}px`;
  };
  el.addEventListener("click", (e) => {
    const b = e.target.closest("button");
    if (!b || b.classList.contains("active")) return;
    $$("button", el).forEach((x) => x.classList.toggle("active", x === b));
    place();
    onChange(b.dataset.v);
  });
  requestAnimationFrame(place);
  new ResizeObserver(place).observe(el);
}
export function tabs(el, onChange) {
  const ink = h('<span class="ink"></span>');
  el.append(ink);
  const place = () => {
    const b = $("button.active", el);
    if (b) { ink.style.left = `${b.offsetLeft}px`; ink.style.width = `${b.offsetWidth}px`; }
  };
  el.addEventListener("click", (e) => {
    const b = e.target.closest("button");
    if (!b) return;
    $$("button", el).forEach((x) => x.classList.toggle("active", x === b));
    place();
    onChange(b.dataset.v);
  });
  requestAnimationFrame(place);
  new ResizeObserver(place).observe(el);
}

// ------------------------------------------------------------------------------------------------ tooltip --
const tip = () => $("#tooltip");
export function showTip(html, x, y) {
  const t = tip();
  t.innerHTML = html;
  t.classList.add("on");
  const w = t.offsetWidth, hgt = t.offsetHeight;
  let left = x + 16, top = y + 14;
  if (left + w > innerWidth - 10) left = x - w - 16;
  if (top + hgt > innerHeight - 10) top = y - hgt - 14;
  t.style.left = `${left}px`;
  t.style.top = `${top}px`;
}
export const hideTip = () => tip().classList.remove("on");

// ------------------------------------------------------------------------------------------------- toasts --
export function toast(msg, kind = "good", ms = 4200) {
  const t = h(`<div class="toast ${kind}">${icon(kind === "good" ? "check" : "alert", 18)}<div>${msg}</div></div>`);
  $("#toasts").append(t);
  setTimeout(() => { t.classList.add("out"); setTimeout(() => t.remove(), 320); }, ms);
}

// ------------------------------------------------------------------------------------------------- drawer --
export function openDrawer(title, bodyHtml) {
  $("#drawer-title").innerHTML = title;
  $("#drawer-body").innerHTML = bodyHtml;
  $("#drawer").classList.add("on");
  $("#drawer").setAttribute("aria-hidden", "false");
  $("#scrim").classList.add("on");
  $("#drawer-body").scrollTop = 0;
  return $("#drawer-body");
}
export function closeDrawer() {
  $("#drawer").classList.remove("on");
  $("#drawer").setAttribute("aria-hidden", "true");
  $("#scrim").classList.remove("on");
}

/** The cited page as an image, the given figures highlighted (GET /evidence/page.png). Click zooms where clicked. */
export function pageShot(path, page, values = []) {
  const src = `${API_BASE}/evidence/page.png?${new URLSearchParams({ doc: path, page, values: values.join(","), dpi: 130 })}`;
  return `<div class="page-shot" data-shot><div class="skeleton" style="position:absolute;inset:0"></div>
    <img alt="Page ${esc(page)} of ${esc(docName(path))}" src="${esc(src)}" onload="this.previousElementSibling.remove()">
    <div class="scan"></div></div>`;
}
document.addEventListener("click", (e) => {
  const shot = e.target.closest("[data-shot]");
  if (!shot || e.target.tagName !== "IMG") return;
  const r = e.target.getBoundingClientRect();
  shot.style.setProperty("--zx", `${((e.clientX - r.left) / r.width) * 100}%`);
  shot.style.setProperty("--zy", `${((e.clientY - r.top) / r.height) * 100}%`);
  shot.classList.toggle("zoom");
});

/** A document page in the drawer: title, the highlighted page, a link to the PDF itself. */
export function showPage(path, page, values = [], title = "") {
  openDrawer(`${icon("doc", 18)} ${esc(title || docName(`${path}#page=${page}`))}`,
    `${values.length ? `<p class="muted" style="margin-top:0">Highlighted: where ${values.map((v) => `<b class="num">${esc(v)}</b>`).join(", ")} appear on the page. Click the page to zoom.</p>`
      : '<p class="muted" style="margin-top:0">Click the page to zoom.</p>'}
     ${pageShot(path, page, values)}
     <p><a class="btn" href="${esc(docLink(path, page))}" target="_blank" rel="noopener">${icon("doc", 16)} Open the PDF at page ${esc(page)}</a></p>`);
}

// --------------------------------------------------------------------------------------- answer rendering --
const FIG = /(?:₹|Rs\.?\s?|INR\s?)?(?<![\w.])-?\d{1,3}(?:,\d{2,3})+(?:\.\d+)?(?:\s?(?:crore|cr|lakh|%|per cent|bps|pp|x))?|(?:₹|Rs\.?\s?|INR\s?)?(?<![\w.,])-?\d+(?:\.\d+)?\s?(?:crore|cr|lakh|%|per cent|bps|pp|x)\b|₹\s?-?\d+(?:\.\d+)?/g;
const CITE = /\[((?:[QRM]\d+)(?:\s*[,;]\s*[QRM]\d+)*)\]/g;

/** Escape, then add markdown-lite (bold, bullets, paragraphs), figure marks and clickable citation chips. */
export function renderAnswer(text, sources = [], { words = true } = {}) {
  const kind = Object.fromEntries(sources.map((s) => [s.id, s.kind]));
  const inline = (line) => {
    let s = esc(line);
    s = s.replace(/\*\*([^*]+)\*\*/g, "<b>$1</b>");
    s = s.replace(FIG, (m) => `<span class="fig">${m}</span>`);
    s = s.replace(CITE, (_, ids) => ids.split(/\s*[,;]\s*/).map(
      (id) => `<button class="cite k-${esc(kind[id] || "x")}" data-cite="${esc(id)}" title="Show source ${esc(id)}">${esc(id)}</button>`).join(""));
    return s;
  };
  const blocks = [];
  let list = [];
  const flush = () => { if (list.length) { blocks.push(`<ul>${list.map((l) => `<li>${inline(l)}</li>`).join("")}</ul>`); list = []; } };
  for (const raw of String(text || "").split(/\n/)) {
    const line = raw.trim();
    if (!line) { flush(); continue; }
    const m = /^(?:[-*•]|\d+[.)])\s+(.*)$/.exec(line);
    if (m) list.push(m[1]);
    else { flush(); blocks.push(`<p>${inline(line)}</p>`); }
  }
  flush();
  let html = blocks.join("");
  if (words && !REDUCED) {                 // word-by-word reveal, text nodes only (tags untouched)
    let i = 0;
    html = html.replace(/>([^<]+)</g, (_, t) => ">" + t.replace(/(\S+)/g, (w) => `<span class="w" style="animation-delay:${Math.min(i++ * 14, 1600)}ms">${w}</span>`) + "<");
  }
  return html;
}

/** Which figures each sentence attributes to which source (mirror of finsight.api.evidence.cited_figures). */
export function citedFigures(text) {
  const out = {};
  for (const sentence of String(text || "").split(/(?<=[.!?])\s+(?=[A-Z("'₹*-])|\n+/)) {
    const ids = [...sentence.matchAll(CITE)].flatMap((m) => m[1].split(/\s*[,;]\s*/));
    if (!ids.length) continue;
    const plain = sentence.replace(CITE, " ").replace(/\bFY\s?\d{2,4}\b|\bQ[1-4]\b|\bH[12]\b|\b(?:19|20)\d{2}\b/g, " ");
    const vals = [...plain.matchAll(/(₹\s?|Rs\.?\s?)?(\d[\d,]*(?:\.\d+)?)\s?(%|per cent|crore|cr\b)?/g)]
      .filter((m) => m[1] || m[3] || /[.,]/.test(m[2]) || m[2].replace(/^0+/, "").length >= 3)
      .map((m) => String(Number(m[2].replace(/,/g, ""))));
    for (const id of ids) {
      out[id] = out[id] || [];
      for (const v of vals) if (!out[id].includes(v)) out[id].push(v);
    }
  }
  return out;
}
