// Market pulse: live ticker tape, sparklines, move badges and the latest-results feed.
// All values come from /market and /market/results (the database as known on the "As of" date); nothing is computed
// here except drawing. A move is always shown with its sign and an arrow, never by colour alone.
import { $, api, asOfParam, esc, indian, state } from "./lib.js";

export const WINDOWS = ["1D", "1W", "1M", "1Y"];
export const WINDOW_LABEL = { "1D": "1 day", "1W": "1 week", "1M": "1 month", "1Y": "1 year" };
export const marketData = (fresh = false) => api("/market", asOfParam(), { fresh });
export const resultsData = (limit = 8) => api("/market/results", { ...asOfParam(), limit });

const MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
export const shortDate = (iso) => { const [y, m, d] = String(iso).split("-").map(Number); return `${d} ${MON[m - 1]} ${y}`; };

export function move(v, { arrow = true, nd = 2 } = {}) {
  if (v === null || v === undefined) return '<span class="mv flat">n/a</span>';
  const cls = v > 0 ? "up" : v < 0 ? "down" : "flat";
  const a = v > 0 ? "▲" : v < 0 ? "▼" : "■";
  return `<span class="mv ${cls}">${arrow ? `<i>${a}</i>` : ""}${v > 0 ? "+" : ""}${v.toFixed(nd)}%</span>`;
}

let sparkId = 0;
export function spark(values, { w = 120, h = 34, cls = "" } = {}) {
  if (!values || values.length < 2) return "";
  const min = Math.min(...values), max = Math.max(...values), span = max - min || 1;
  const pts = values.map((v, i) => [(i / (values.length - 1)) * w, h - 3 - ((v - min) / span) * (h - 6)]);
  const d = pts.map((p, i) => `${i ? "L" : "M"}${p[0].toFixed(1)},${p[1].toFixed(1)}`).join("");
  let len = 0;
  for (let i = 1; i < pts.length; i++) len += Math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]);
  const up = values[values.length - 1] >= values[0];
  const id = `sg${++sparkId}`;
  const [ex, ey] = pts[pts.length - 1];
  return `<svg class="spark ${up ? "up" : "down"} ${cls}" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" aria-hidden="true">
    <defs><linearGradient id="${id}" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="currentColor" stop-opacity=".32"/>
      <stop offset="1" stop-color="currentColor" stop-opacity="0"/></linearGradient></defs>
    <path class="sa" d="${d}L${w},${h}L0,${h}Z" fill="url(#${id})"/>
    <path class="sl" d="${d}" pathLength="${Math.round(len)}" style="--len:${Math.round(len)}"/>
    <circle class="se" cx="${ex.toFixed(1)}" cy="${ey.toFixed(1)}" r="2.4"/></svg>`;
}

// ----------------------------------------------------------------------------------------------- ticker tape --
export function initTape() {
  const el = $("#tape");
  if (!el) return;
  const load = async () => {
    try {
      const m = await marketData(true);
      const cos = [...m.companies].sort((a, b) => a.symbol.localeCompare(b.symbol));
      const item = (x, isIndex) => `<a class="tk${isIndex ? " idx" : ""}" ${isIndex ? "" : `href="#/company/${esc(x.symbol)}"`}
          title="${esc(x.name)}: close ${esc(shortDate(x.date))}"><b>${esc(isIndex ? "NIFTY IT" : x.symbol)}</b>
          <span class="num">${isIndex ? "" : "₹"}${esc(indian(x.last, 2))}</span>${move(x.chg["1D"])}</a>`;
      const run = (m.index ? item(m.index, true) : "") + cos.map((x) => item(x, false)).join("");
      const ups = cos.filter((x) => x.chg["1D"] > 0).length, downs = cos.filter((x) => x.chg["1D"] < 0).length;
      el.innerHTML = `<div class="tape-label" title="Daily closes from Yahoo Finance, as stored in FinSight">
          <i class="live"></i>${state.asOf ? "Close" : "Last close"} ${esc(shortDate(m.through))}
          <span class="breadth"><span class="mv up"><i>▲</i>${ups}</span><span class="mv down"><i>▼</i>${downs}</span></span></div>
        <div class="tape-track"><div class="tape-run">${run}</div><div class="tape-run" aria-hidden="true">${run}</div></div>`;
      el.classList.add("on");
    } catch { el.classList.remove("on"); }
  };
  load();
  addEventListener("finsight:asof", load);
  setInterval(() => { if (document.visibilityState === "visible") load(); }, 5 * 60 * 1000);
}

// ----------------------------------------------------------------------------------------- results feed --
export async function resultsFeed(host, { limit = 10 } = {}) {
  if (!host) return;
  let feed;
  try { feed = await resultsData(limit); } catch { host.remove(); return; }
  if (!feed.length) { host.remove(); return; }
  host.innerHTML = `<div class="feed-head"><span class="eyebrow">Latest results filed</span>
      <span class="faint">Quarterly revenue and its change on the same quarter a year earlier, newest filing first</span></div>
    <div class="feed stagger">${feed.map((f, i) => `
      <a class="card hover feed-item" style="--i:${i}" href="#/company/${esc(f.symbol)}">
        <div class="feed-top"><b>${esc(f.symbol)}</b><span class="faint">${esc(f.period)}</span></div>
        <div class="feed-name">${esc(f.name)}</div>
        <div class="feed-num"><span class="num">₹${esc(indian(f.revenue_cr, 0))}<small> cr</small></span>${move(f.revenue_yoy, { nd: 1 })}</div>
        <div class="feed-foot">filed ${esc(shortDate(f.filed))}</div>
      </a>`).join("")}</div>`;
}
