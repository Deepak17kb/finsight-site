// Guided tour: a spotlight moves over the main controls and a card explains each one. Arrow keys move, Escape
// closes. A step whose target is missing or hidden is skipped. Offered once to first-time visitors on Home.
import { $, h, esc, icon, REDUCED } from "./lib.js";

export const TOUR = [
  { sel: ".brand", title: "Welcome to FinSight",
    text: "A research assistant for 26 listed Indian IT, AI and fintech companies. This tour takes about a minute." },
  { sel: '#nav [data-id="ask"]', title: "Ask",
    text: "Ask in plain English. Each answer cites its sources, and code checks every number before you see it." },
  { sel: '#nav [data-id="companies"]', title: "Companies",
    text: "One page per company: results, margins, price against NIFTY IT, governance and, for five companies, what management said." },
  { sel: '#nav [data-id="screener"]', title: "Compare",
    text: "Rank all 26 companies on one measure, or plot revenue growth against margin." },
  { sel: '#nav [data-id="trust"]', title: "Trust",
    text: "What FinSight's own checks found: errors in companies' filings, its own mistakes, and trick-question tests." },
  { sel: "#timemachine", title: "As of",
    text: "Pick a past date and every page uses only what was public on that day. No look-ahead." },
  { sel: "#open-palette", title: "Search",
    text: "Press Ctrl K (or /) to jump to any company or page, or type a question." },
  { sel: '#nav [data-id="about"]', title: "How it works",
    text: "The full explanation: one question followed step by step, measured results, limits and a glossary." },
];

const visible = (el) => el && el.getClientRects().length && getComputedStyle(el).visibility !== "hidden";
let active = null;

export function startTour(steps = TOUR) {
  if (active) active.close();
  localStorage.setItem("finsight-toured", "1");
  const live = steps.filter((s) => visible(document.querySelector(s.sel)));
  if (!live.length) return;
  const ui = h(`<div class="tour" role="dialog" aria-modal="true" aria-label="Guided tour">
    <div class="tour-hole"></div>
    <div class="tour-card" tabindex="-1"><div class="tour-top"><span class="tour-n"></span>
      <button class="icon-btn sm tour-x" aria-label="Close the tour">${icon("x", 15)}</button></div>
      <h3></h3><p></p>
      <div class="tour-dots" aria-hidden="true">${live.map(() => "<i></i>").join("")}</div>
      <div class="tour-nav"><button class="btn sm tour-back">Back</button><button class="btn primary sm tour-next">Next</button></div>
    </div></div>`);
  document.body.append(ui);
  const hole = $(".tour-hole", ui), card = $(".tour-card", ui);
  const before = document.activeElement;
  let i = 0;

  const place = () => {
    const el = document.querySelector(live[i].sel);
    if (!el) return;
    const r = el.getBoundingClientRect(), pad = 6;
    Object.assign(hole.style, { left: `${r.left - pad}px`, top: `${r.top - pad}px`, width: `${r.width + pad * 2}px`, height: `${r.height + pad * 2}px` });
    const cw = card.offsetWidth, ch = card.offsetHeight;
    const below = r.bottom + 16 + ch < innerHeight;
    const top = below ? r.bottom + 16 : Math.max(12, r.top - ch - 16);
    const left = Math.min(innerWidth - cw - 12, Math.max(12, r.left + r.width / 2 - cw / 2));
    Object.assign(card.style, { left: `${left}px`, top: `${top}px` });
    card.dataset.side = below ? "below" : "above";
  };
  const show = (k) => {
    i = Math.max(0, Math.min(live.length - 1, k));
    const s = live[i];
    $(".tour-n", ui).textContent = `${i + 1} of ${live.length}`;
    $("h3", card).textContent = s.title;
    $("p", card).innerHTML = esc(s.text);
    [...$(".tour-dots", ui).children].forEach((d, j) => d.classList.toggle("on", j <= i));
    $(".tour-back", ui).disabled = i === 0;
    $(".tour-next", ui).textContent = i === live.length - 1 ? "Done" : "Next";
    card.classList.remove("pop"); void card.offsetWidth; if (!REDUCED) card.classList.add("pop");
    place();
    card.focus({ preventScroll: true });
  };
  const close = () => {
    removeEventListener("resize", place); removeEventListener("scroll", place, true); removeEventListener("keydown", keys, true);
    ui.classList.add("out");
    setTimeout(() => ui.remove(), REDUCED ? 0 : 220);
    active = null;
    before?.focus?.({ preventScroll: true });
  };
  const keys = (e) => {
    if (e.key === "Escape") { e.preventDefault(); close(); }
    else if (e.key === "ArrowRight" || e.key === "Enter") { e.preventDefault(); i === live.length - 1 ? close() : show(i + 1); }
    else if (e.key === "ArrowLeft") { e.preventDefault(); show(i - 1); }
    else if (e.key === "Tab") { e.preventDefault(); (document.activeElement === $(".tour-next", ui) ? $(".tour-x", ui) : $(".tour-next", ui)).focus(); }
  };
  $(".tour-x", ui).addEventListener("click", close);
  $(".tour-back", ui).addEventListener("click", () => show(i - 1));
  $(".tour-next", ui).addEventListener("click", () => (i === live.length - 1 ? close() : show(i + 1)));
  ui.addEventListener("click", (e) => { if (e.target === ui) close(); });
  addEventListener("resize", place); addEventListener("scroll", place, true); addEventListener("keydown", keys, true);
  window.scrollTo({ top: 0, behavior: "instant" });
  requestAnimationFrame(() => { ui.classList.add("on"); show(0); });
  active = { close };
}

// First visit: a small card offers the tour. Shown once per browser; dismissing it counts.
export function offerTour() {
  if (localStorage.getItem("finsight-toured") || document.querySelector(".tour-offer")) return;
  const o = h(`<div class="tour-offer" role="region" aria-label="New here?">
    <b>New here?</b><span>A one-minute tour of what FinSight does and where things are.</span>
    <div><button class="btn primary sm">${icon("spark", 14)} Take the tour</button><button class="btn sm">No thanks</button></div></div>`);
  const [yes, no] = o.querySelectorAll("button");
  const drop = () => { localStorage.setItem("finsight-toured", "1"); o.classList.add("out"); setTimeout(() => o.remove(), 250); };
  yes.addEventListener("click", () => { drop(); startTour(); });
  no.addEventListener("click", drop);
  document.body.append(o);
  requestAnimationFrame(() => o.classList.add("on"));
}
