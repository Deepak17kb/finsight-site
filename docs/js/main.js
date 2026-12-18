// App shell: hash router with view transitions, navigation, theme, time machine, command palette, API status.
import { $, $$, api, esc, h, icon, state, transition, closeDrawer, toast, REDUCED, SEG, API_BASE, usesSnapshot } from "./lib.js";
import { initFx } from "./fx.js";
import { initTape } from "./market.js";
import { startTour } from "./tour.js";

const ROUTES = [
  { id: "overview", label: "Home", icon: "chart", load: () => import("./pages/overview.js") },
  { id: "ask", label: "Ask", icon: "ask", load: () => import("./pages/ask.js") },
  { id: "companies", label: "Companies", icon: "companies", load: () => import("./pages/companies.js") },
  { id: "screener", label: "Compare", icon: "screener", load: () => import("./pages/screener.js") },
  { id: "trust", label: "Trust", icon: "trust", load: () => import("./pages/trust.js") },
  { id: "about", label: "How it works", icon: "about", load: () => import("./pages/about.js") },
  // Reached from the Trust tabs, not the menu.
  { id: "redteam", label: "Red-team tests", icon: "redteam", hidden: true, navAs: "trust", load: () => import("./pages/redteam.js") },
];
const COMPANY = { load: () => import("./pages/company.js") };
const TIME_AWARE = new Set(["overview", "ask", "companies", "company", "screener"]);

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
function longDate(iso) {
  const [y, m, d] = String(iso).split("-").map(Number);
  return y && m && d ? `${d} ${MONTHS[m - 1]} ${y}` : String(iso);
}

let current = null;
let renderToken = 0;

function parse() {
  const [id, arg] = location.hash.replace(/^#\/?/, "").split("/");
  if (id === "company" && arg) return { id: "company", arg: decodeURIComponent(arg) };
  return { id: ROUTES.some((r) => r.id === id) ? id : "overview", arg: null };
}

async function render() {
  const route = parse();
  const token = ++renderToken;
  const def = route.id === "company" ? COMPANY : ROUTES.find((r) => r.id === route.id);
  const navId = route.id === "company" ? "companies" : (def.navAs || route.id);
  $$("#nav .nav-item").forEach((a) => a.classList.toggle("active", a.dataset.id === navId));
  document.body.dataset.page = route.id;                      // the price ticker shows on Home only
  const mod = await def.load();
  if (token !== renderToken) return;
  // The new page (with its skeletons) goes in at once and the slide runs straight away; its data fills in after.
  // Waiting for render() here froze the old page until the data arrived, over a second on the hosted API.
  const swap = () => {
    if (current) { current.dead = true; current.cleanup?.(); }
    const view = $("#view");
    view.innerHTML = "";
    const page = h('<div class="page"></div>');
    view.append(page);
    crumbs(route);
    window.scrollTo({ top: 0, behavior: "instant" });
    const entry = { cleanup: null, dead: false };
    current = entry;
    Promise.resolve(mod.render(page, route.arg))
      .then((c) => { if (entry.dead) c?.(); else entry.cleanup = c; })
      .catch((err) => console.error("page render failed", err));
  };
  const vt = transition(swap);
  if (!vt) return;
  try { await vt.finished; } catch { /* a newer navigation interrupted this one */ }
}

function crumbs(route) {
  const r = ROUTES.find((x) => x.id === route.id);
  const c = $("#crumbs");
  if (route.id === "company") {
    const co = state.companies.find((x) => x.symbol === route.arg);
    c.innerHTML = `<a href="#/companies">Companies</a> ${icon("arrow", 14)} <b>${esc(co?.name || route.arg)}</b>`;
    document.title = `${co?.name || route.arg} · FinSight`;
  } else {
    c.innerHTML = "";                                         // the top bar already shows where you are
    document.title = route.id === "overview" ? "FinSight · Equity research" : `${r?.label || "Home"} · FinSight`;
  }
  $("#timemachine").style.visibility = TIME_AWARE.has(route.id) ? "visible" : "hidden";
}

// ------------------------------------------------------------------------------------------------ theme --
function setThemeIcon() {
  $("#theme").innerHTML = icon(document.documentElement.dataset.theme === "light" ? "moon" : "sun", 17);
}
function toggleTheme(e) {
  const next = document.documentElement.dataset.theme === "light" ? "dark" : "light";
  const apply = () => { document.documentElement.dataset.theme = next; localStorage.setItem("finsight-theme", next); setThemeIcon(); };
  if (!document.startViewTransition || REDUCED || document.visibilityState !== "visible") { apply(); return; }
  const r = e?.currentTarget?.getBoundingClientRect?.();       // the new theme spreads out from the toggle
  if (r) { document.documentElement.style.setProperty("--tx", `${r.left + r.width / 2}px`); document.documentElement.style.setProperty("--ty", `${r.top + r.height / 2}px`); }
  document.documentElement.classList.add("vt-theme");          // one snapshot of the whole page
  const vt = document.startViewTransition(apply);
  vt.finished.finally(() => document.documentElement.classList.remove("vt-theme")).catch(() => {});
}

// -------------------------------------------------------------------------------------------- time machine --
function setAsOf(v, announce = true) {
  state.asOf = v || "";
  sessionStorage.setItem("finsight-asof", state.asOf);
  const on = Boolean(state.asOf);
  $("#asof").value = state.asOf || new Date().toISOString().slice(0, 10);
  $("#timemachine").classList.toggle("on", on);
  const b = $("#tm-banner");
  b.classList.toggle("on", on);
  b.firstElementChild.innerHTML = on
    ? `${icon("clock", 17)} <span><b>Point-in-time view: ${esc(longDate(state.asOf))}.</b> Only data published by this date is used. Later results, restatements and documents are excluded.</span>`
    : "";
  dispatchEvent(new Event("finsight:asof"));
  if (announce) {
    toast(on ? `Showing data as of ${esc(longDate(state.asOf))}` : "Showing current data", on ? "warn" : "good", 2600);
    if (TIME_AWARE.has(parse().id)) render();
  }
}

// ------------------------------------------------------------------------------------------ command palette --
let palItems = [], palSel = 0;
function openPalette() {
  $("#palette").classList.add("on");
  const inp = $("#palette-input");
  inp.value = "";
  fillPalette("");
  setTimeout(() => inp.focus(), 30);
}
function closePalette() { $("#palette").classList.remove("on"); }
function fillPalette(q) {
  const ql = q.trim().toLowerCase();
  const pages = ROUTES.map((r) => ({ icon: r.icon, label: r.label, hint: "Page", go: () => (location.hash = `#/${r.id}`) }));
  const cos = state.companies.map((c) => ({
    icon: "companies", label: `${c.name}`, hint: c.symbol, color: SEG[c.segment],
    go: () => (location.hash = `#/company/${c.symbol}`),
  }));
  const extra = [{ icon: document.documentElement.dataset.theme === "light" ? "moon" : "sun", label: "Switch theme", hint: "Action", go: () => toggleTheme() }];
  extra.push({ icon: "spark", label: "Take the guided tour", hint: "Action", go: () => startTour() });
  if (state.asOf) extra.push({ icon: "clock", label: "Return to current data", hint: "Action", go: () => setAsOf("") });
  let items = [...pages, ...cos, ...extra].filter((it) => !ql || `${it.label} ${it.hint}`.toLowerCase().includes(ql));
  if (ql.length > 3) items.unshift({ icon: "ask", label: `Ask: “${q.trim()}”`, hint: "Enter", go: () => askFromAnywhere(q.trim()) });
  palItems = items.slice(0, 40);
  palSel = 0;
  $("#palette-list").innerHTML = palItems.map((it, i) =>
    `<li data-i="${i}" class="${i === 0 ? "sel" : ""}">${it.color ? `<i class="seg-dot" style="background:${it.color}"></i>` : icon(it.icon, 17)}<span>${esc(it.label)}</span><span class="k">${esc(it.hint)}</span></li>`).join("")
    || '<li class="faint">Nothing matches.</li>';
}
function movePalette(d) {
  if (!palItems.length) return;
  palSel = (palSel + d + palItems.length) % palItems.length;
  $$("#palette-list li").forEach((li, i) => li.classList.toggle("sel", i === palSel));
  $("#palette-list li.sel")?.scrollIntoView({ block: "nearest" });
}
function runPalette(i = palSel) {
  const it = palItems[i];
  if (!it) return;
  closePalette();
  it.go();
}
export function askFromAnywhere(q) {
  sessionStorage.setItem("finsight-pending-q", q);
  if (parse().id === "ask") window.dispatchEvent(new CustomEvent("finsight:ask", { detail: q }));
  else location.hash = "#/ask";
}
window.finsightAsk = askFromAnywhere;

// -------------------------------------------------------------------------------------------------- boot --
async function boot() {
  $("#nav").innerHTML = ROUTES.filter((r) => !r.hidden).map((r) =>
    `<a class="nav-item" href="#/${r.id}" data-id="${r.id}">${icon(r.icon, 15)}<span>${esc(r.label)}</span></a>`).join("");
  initFx();
  initTape();
  setThemeIcon();
  $("#theme").addEventListener("click", toggleTheme);
  $("#tour-btn").addEventListener("click", () => startTour());
  $("#asof").max = new Date().toISOString().slice(0, 10);
  $("#asof").min = "2018-04-01";
  setAsOf(state.asOf, false);
  $("#asof").addEventListener("change", (e) => {
    const v = e.target.value, today = new Date().toISOString().slice(0, 10);
    setAsOf(v && v < today ? v : "");
  });
  $("#asof-reset").addEventListener("click", () => setAsOf(""));
  $("#open-palette").addEventListener("click", openPalette);
  $("#palette").addEventListener("click", (e) => {
    const li = e.target.closest("li[data-i]");
    if (li) runPalette(Number(li.dataset.i));
    else if (!e.target.closest(".box")) closePalette();
  });
  $("#palette-input").addEventListener("input", (e) => fillPalette(e.target.value));
  $("#palette-input").addEventListener("keydown", (e) => {
    if (e.key === "ArrowDown") { e.preventDefault(); movePalette(1); }
    if (e.key === "ArrowUp") { e.preventDefault(); movePalette(-1); }
    if (e.key === "Enter") { e.preventDefault(); runPalette(); }
  });
  $("#scrim").addEventListener("click", closeDrawer);
  $("#drawer-close").addEventListener("click", closeDrawer);
  document.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); openPalette(); }
    if (e.key === "Escape") { closePalette(); closeDrawer(); }
    if (e.key === "/" && !/INPUT|TEXTAREA/.test(document.activeElement.tagName)) { e.preventDefault(); openPalette(); }
  });
  window.addEventListener("hashchange", render);
  // Hovering or focusing a menu item loads that page's code ahead of the click.
  $("#nav").addEventListener("pointerover", (e) => ROUTES.find((r) => r.id === e.target.closest(".nav-item")?.dataset.id)?.load());
  $("#nav").addEventListener("focusin", (e) => ROUTES.find((r) => r.id === e.target.closest(".nav-item")?.dataset.id)?.load());
  if (usesSnapshot) fetch(`${API_BASE}/health`).catch(() => {});  // wake the hosted API now, so questions are quick later

  try {
    const [health, cos] = await Promise.all([api("/health"), api("/companies")]);
    state.companies = cos;
    state.demo = Boolean(health.demo);
    $("#api-status").textContent = `Connected · ${health.companies} companies${health.demo ? " · demo" : ""}`;
    const fresh = [];
    if (health.prices_through) fresh.push(`Prices to ${longDate(health.prices_through)}`);
    if (health.latest_filing) fresh.push(`Latest filing ${longDate(health.latest_filing)}`);
    $("#api-fresh").textContent = fresh.join(" · ");
    state.health = health;
    if (state.demo) {
      $(".site-foot").insertAdjacentHTML("afterbegin", `<span><b>Hosted demo:</b> a snapshot of figures, prices and
        governance data. Document search runs only in the full local system.</span>`);
      $("#api-status").textContent = `Hosted demo · ${health.companies} companies`;
    }
  } catch {
    $("#api-dot").classList.add("off");
    $("#api-status").textContent = "Server not reachable";
  }
  render();
  const idle = window.requestIdleCallback || ((f) => setTimeout(f, 1500));
  idle(() => { [...ROUTES, COMPANY].forEach((r) => r.load()); });   // every page's code, once the first page is up
}
boot();
