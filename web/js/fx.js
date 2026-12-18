// Motion and atmosphere: ambient backdrop, cursor light, loading bar, sliding nav highlight,
// card spotlight and tilt, click ripples and scroll reveal. Pure decoration: nothing here changes data or routing.
import { $, $$, REDUCED } from "./lib.js";

const FINE = matchMedia("(pointer: fine)").matches;

export function initFx() {
  ambient();
  loadbar();
  navInk();
  pointerFx();
  ripples();
  reveal();
  magnetic();
  scrollProgress();
}

function scrollProgress() {
  const bar = document.createElement("div");
  bar.className = "scroll-progress";
  $(".topbar")?.append(bar);
  let raf = 0;
  const update = () => {
    raf = 0;
    const max = document.documentElement.scrollHeight - innerHeight;
    bar.style.transform = `scaleX(${max > 0 ? Math.min(1, scrollY / max) : 0})`;
    $(".topbar")?.classList.toggle("scrolled", scrollY > 4);
  };
  addEventListener("scroll", () => { if (!raf) raf = requestAnimationFrame(update); }, { passive: true });
  addEventListener("hashchange", () => setTimeout(update, 600));
}

// Primary buttons lean a few pixels towards the pointer.
function magnetic() {
  if (REDUCED || !FINE) return;
  let cur = null;
  const release = () => { if (cur) { cur.style.transform = ""; cur = null; } };
  document.addEventListener("pointermove", (e) => {
    const b = e.target.closest?.(".btn.primary, .send");
    if (b !== cur) release();
    if (!b || b.disabled) return;
    cur = b;
    const r = b.getBoundingClientRect();
    const dx = (e.clientX - r.left - r.width / 2) / (r.width / 2), dy = (e.clientY - r.top - r.height / 2) / (r.height / 2);
    b.style.transform = `translate(${(dx * 4).toFixed(1)}px, ${(dy * 3).toFixed(1)}px)`;
  }, { passive: true });
}

// Page titles decode in: a short wave of random glyphs sweeps across the text, then settles on the real words.
const GLYPHS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789#%&+=<>";
function decode(el) {
  if (REDUCED || el.dataset.decoded) return;
  el.dataset.decoded = "1";
  const nodes = [];
  const w = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
  while (w.nextNode()) nodes.push(w.currentNode);
  const orig = nodes.map((n) => n.nodeValue);
  const total = orig.reduce((a, t) => a + t.length, 0);
  if (!total) return;
  el.setAttribute("aria-label", el.textContent);
  const dur = Math.min(900, 300 + total * 12), t0 = performance.now(), band = 0.18;
  const step = (t) => {
    const p = Math.min(1, (t - t0) / dur);
    let k = 0;
    nodes.forEach((n, i) => {
      let out = "";
      for (const ch of orig[i]) {
        const pos = k++ / total;
        const settled = pos < p * (1 + band) - band, untouched = pos > p * (1 + band);
        out += ch === " " || settled || untouched ? ch : GLYPHS[(Math.random() * GLYPHS.length) | 0];
      }
      n.nodeValue = out;
    });
    if (p < 1) requestAnimationFrame(step);
    else { nodes.forEach((n, i) => { n.nodeValue = orig[i]; }); el.removeAttribute("aria-label"); }
  };
  requestAnimationFrame(step);
}

// Paper grain: one small noise tile drawn once on a canvas. (An SVG noise filter here was re-drawn on every repaint
// beneath it, which halved the frame rate.) Warm grey, soft speckle.
function grainTile() {
  const n = 120, c = document.createElement("canvas");
  c.width = c.height = n;
  const g = c.getContext("2d"), img = g.createImageData(n, n), d = img.data;
  for (let i = 0; i < d.length; i += 4) {
    d[i] = 128; d[i + 1] = 115; d[i + 2] = 90;
    const n = (Math.random() + Math.random()) / 2;          // softer than uniform noise, like the old fractal filter
    d[i + 3] = Math.max(0, Math.min(1, (n - 0.5) * 0.9 + 0.2)) * 255;
  }
  g.putImageData(img, 0, 0);
  document.documentElement.style.setProperty("--grain-img", `url(${c.toDataURL()})`);
}

function ambient() {
  grainTile();
  const el = document.createElement("div");
  el.className = "ambient";
  el.setAttribute("aria-hidden", "true");
  el.innerHTML = '<div class="grid"></div><i class="orb o1"></i><i class="orb o2"></i><i class="orb o3"></i><i class="cursor"></i>';
  document.body.prepend(el);
  if (REDUCED || !FINE) return;
  const c = el.querySelector(".cursor");
  let x = 0, y = 0, raf = 0;
  addEventListener("pointermove", (e) => {
    x = e.clientX; y = e.clientY;
    if (!raf) raf = requestAnimationFrame(() => { raf = 0; c.style.setProperty("--px", `${x}px`); c.style.setProperty("--py", `${y}px`); });
  }, { passive: true });
}

function loadbar() {
  const bar = document.createElement("div");
  bar.className = "loadbar";
  document.body.append(bar);
  let n = 0, t = 0;
  const set = () => { clearTimeout(t); if (n > 0) bar.classList.add("on"); else t = setTimeout(() => bar.classList.remove("on"), 250); };
  const orig = window.fetch.bind(window);
  window.fetch = (...args) => {
    n++; set();
    return orig(...args).finally(() => { n = Math.max(0, n - 1); set(); });
  };
}

function navInk() {
  const nav = $("#nav");
  if (!nav) return;
  const ink = document.createElement("div");
  ink.className = "nav-ink";
  nav.prepend(ink);
  const place = () => {
    const a = $(".nav-item.active", nav);
    if (!a) { if (ink.classList.contains("on")) ink.classList.remove("on"); return; }
    ink.style.transform = `translate(${a.offsetLeft}px, ${a.offsetTop}px)`;   // works for a row or a column of links
    ink.style.width = `${a.offsetWidth}px`;
    ink.style.height = `${a.offsetHeight}px`;
    if (nav.scrollWidth > nav.clientWidth) a.scrollIntoView({ block: "nearest", inline: "nearest" });
    if (!ink.classList.contains("on")) ink.classList.add("on");
  };
  new MutationObserver((muts) => { if (muts.some((m) => m.target !== ink)) place(); })
    .observe(nav, { attributes: true, subtree: true, attributeFilter: ["class"] });
  addEventListener("resize", place);
  document.fonts?.ready.then(place);                          // link widths change when the web fonts arrive
  place();
}

function pointerFx() {
  if (!FINE) return;
  let tilted = null;
  const untilt = () => { if (tilted) { tilted.style.removeProperty("--rx"); tilted.style.removeProperty("--ry"); tilted = null; } };
  let ev = null, raf = 0;
  document.addEventListener("pointermove", (e) => {
    ev = e;
    if (!raf) raf = requestAnimationFrame(() => { raf = 0; move(ev); });
  }, { passive: true });
  const move = (e) => {
    const card = e.target.closest?.(".card");
    if (!card) { untilt(); return; }
    const r = card.getBoundingClientRect();
    const mx = e.clientX - r.left, my = e.clientY - r.top;
    card.style.setProperty("--mx", `${mx}px`);
    card.style.setProperty("--my", `${my}px`);
    if (REDUCED || !card.classList.contains("kpi")) { untilt(); return; }
    if (tilted !== card) untilt();
    tilted = card;
    card.style.setProperty("--ry", `${((mx / r.width) - 0.5) * 8}deg`);
    card.style.setProperty("--rx", `${(0.5 - (my / r.height)) * 8}deg`);
  };
  document.addEventListener("pointerleave", untilt);
}

function ripples() {
  if (REDUCED) return;
  document.addEventListener("pointerdown", (e) => {
    const t = e.target.closest?.(".btn, .chip, .icon-btn, .nav-item, .search-trigger, .range button, .segmented button");
    if (!t || t.disabled) return;
    const r = t.getBoundingClientRect();
    const d = Math.max(r.width, r.height) * 2.2;
    const s = document.createElement("span");
    s.className = "ripple";
    s.style.cssText = `width:${d}px;height:${d}px;left:${e.clientX - r.left - d / 2}px;top:${e.clientY - r.top - d / 2}px`;
    t.append(s);
    s.addEventListener("animationend", () => s.remove());
  });
}

const REVEAL = ".card, .table-wrap, h2.section, .section-sub";
const TITLES = "h1.title, .hero h1";
function reveal() {
  const view = $("#view");
  if (!view || REDUCED || !("IntersectionObserver" in window)) return;
  const io = new IntersectionObserver((entries) => {
    let i = 0;
    for (const en of entries) {
      if (!en.isIntersecting) continue;
      en.target.style.setProperty("--rd", `${Math.min(i++, 8) * 60}ms`);
      en.target.classList.add("in");
      io.unobserve(en.target);
      const el = en.target;
      const done = (ev) => {
        if (ev.target !== el || ev.propertyName !== "transform") return;
        el.removeEventListener("transitionend", done);
        el.classList.remove("rv", "in");
        el.style.removeProperty("--rd");
      };
      el.addEventListener("transitionend", done);
    }
  }, { threshold: 0.06, rootMargin: "0px 0px -4% 0px" });
  const take = (el) => {
    if (el.closest(".stagger, .rv, .drawer, .composer")) return;
    el.classList.add("rv");
    io.observe(el);
  };
  new MutationObserver((muts) => {
    for (const m of muts) for (const n of m.addedNodes) {
      if (n.nodeType !== 1) continue;
      if (n.matches(REVEAL)) take(n);
      $$(REVEAL, n).forEach(take);
      if (n.matches(TITLES)) decode(n);
      $$(TITLES, n).forEach(decode);
    }
  }).observe(view, { childList: true, subtree: true });
}
