"""Quant Agent: read-only text-to-SQL on the approved ``quant`` views, and the ratio engine.

Text-to-SQL model routing (measured, README "Text-to-SQL"): Gemini first (dev lenient execution accuracy
0.88), then the fine-tuned local ``finsight-sql`` when Ollama has it (0.82; base Qwen3-4B 0.30), then Groq. Generated SQL runs on the Quant Agent's own login role
(migration 012) in a READ ONLY transaction under SET LOCAL ROLE finsight_quant (finsight/quant/sql.py).

The ratio engine is deterministic code over the point-in-time fact reader, so it also serves ``as_of``
questions, which the quant views (as known today) cannot.
"""

from __future__ import annotations

import re
import time
from datetime import date
from decimal import Decimal
from functools import lru_cache

import numpy as np
import pandas as pd
import requests
from sqlalchemy import Connection
from sqlalchemy.exc import DBAPIError

from finsight.agents.schemas import Evidence, LLMCall, Task, ToolCall
from finsight.analysis.ratios import compute_ratios
from finsight.config import get_settings
from finsight.db import get_quant_engine
from finsight.facts import facts_frame
from finsight.llm import LLMError, complete_text
from finsight.rag.answer import _indian
from finsight.quant.sql import SQLResult, UnsafeSQL, run_sql, schema_prompt
from finsight.quant.text2sql import MAX_TOKENS, extract_sql

FINETUNED_SQL_MODEL = "finsight-sql"
MAX_SHOWN_ROWS = 40
NOTE = ("fiscal_year 2026 = FY2026 = April 2025 to March 2026; fiscal_quarter 1 = April-June. Money in INR crore "
        "unless the unit column says otherwise. Figures as known today, from exchange XBRL filings checked against "
        "the annual reports.")


@lru_cache(maxsize=1)
def ollama_models() -> frozenset[str]:
    try:
        r = requests.get(f"{get_settings().ollama_host}/api/tags", timeout=3)
        r.raise_for_status()
        return frozenset(m["name"].split(":")[0] for m in r.json().get("models", []))
    except (requests.RequestException, ValueError, KeyError):
        return frozenset()


def sql_routes() -> list[tuple[str, str | None]]:
    """(provider, model) in the order they are tried.

    Decided on the dev set's lenient score, as fixed before the fine-tune was trained (README "Text-to-SQL"):
    Gemini 0.877, finsight-sql 0.822 (paired difference -0.055, 95% CI -0.123 to +0.014), so Gemini stays first.
    The fine-tune is the first fallback: measured, local, no rate limit. Groq's SQL accuracy was never measured."""
    if FINETUNED_SQL_MODEL in ollama_models():
        return [("gemini", None), ("ollama", FINETUNED_SQL_MODEL), ("groq", None)]
    return [("gemini", None), ("groq", None)]


def _fmt(v) -> str:
    """Database numerics in Indian grouping, as the reports print them (2,67,021.5); integers (years) as they are."""
    if v is None:
        return "NULL"
    if isinstance(v, Decimal):
        return _indian(v.normalize() if v == v.to_integral_value() else v)
    if isinstance(v, float):
        return f"{v:.4f}".rstrip("0").rstrip(".")
    return str(v)


def render(res: SQLResult, limit: int = MAX_SHOWN_ROWS) -> str:
    if not res.rows:
        return "The query returned no rows."
    lines = [" | ".join(res.columns)] + [" | ".join(_fmt(v) for v in r) for r in res.rows[:limit]]
    more = len(res.rows) - limit
    tail = f"\n... {more} more rows not shown" if more > 0 else ""
    return f"Rows ({len(res.rows)}{'+' if res.truncated else ''}):\n" + "\n".join(lines) + tail


def _execute(sql: str, fallback: Connection) -> tuple[SQLResult, str]:
    """Run on the Quant Agent's own login; without one, on a fresh app connection (still SET ROLE + read only)."""
    eng = get_quant_engine(fallback.engine.url.database)
    if eng is not None:
        with eng.connect() as c:
            return run_sql(c, sql), "finsight_quant_login"
    with fallback.engine.connect() as c:
        return run_sql(c, sql), "app+set_role"


def sql_tool(conn: Connection, task: Task) -> tuple[list[Evidence], ToolCall, list[LLMCall]]:
    t0, llm_calls, errors = time.time(), [], []
    system = schema_prompt()
    for provider, model in sql_routes():
        prompt = task.question
        for attempt in (1, 2):
            try:
                reply, rep = complete_text(system, prompt, provider=provider, model=model, max_tokens=MAX_TOKENS)
            except (LLMError, OSError, requests.RequestException) as e:
                errors.append(f"{provider}: {type(e).__name__}: {str(e)[:160]}")
                break
            llm_calls.append(LLMCall(step="sql", provider=rep.provider, model=rep.model, seconds=rep.seconds,
                                     cached=rep.cached, prompt_chars=len(system) + len(prompt), reply_chars=len(reply)))
            sql = extract_sql(reply)
            try:
                res, via = _execute(sql, conn)
            except (UnsafeSQL, DBAPIError) as e:
                msg = str(getattr(e, "orig", e)).splitlines()[0][:200]
                errors.append(f"{provider} attempt {attempt}: {msg}")
                if provider == "ollama":            # the fine-tune is trained on the bare question; no repair prompt
                    break
                prompt = (f"{task.question}\n\nYour previous SQL failed with: {msg}\nPrevious SQL: {sql}\n"
                          "Answer with one corrected PostgreSQL SELECT statement and nothing else.")
                continue
            if not res.rows and task.symbols and attempt == 1 and provider != "ollama":
                # Zero rows for a question the planner resolved to companies: usually a name filter that does not
                # match the stored name ("C.E. Info Systems" vs "C.E. Info Systems (MapmyIndia)"; red-team run
                # 2026-12-14). Retry once, filtering by symbol. Successful queries are unaffected.
                syms = ", ".join(f"'{x}'" for x in task.symbols)
                prompt = (f"{task.question}\n\nYour previous SQL returned no rows: {sql}\nThe question is about "
                          f"symbol IN ({syms}). Filter companies by symbol, not by name (stored names may differ from "
                          "the question's wording). Answer with one corrected PostgreSQL SELECT statement and nothing else.")
                errors.append(f"{provider} attempt 1: no rows; retried filtering by symbol")
                continue
            ev = Evidence(id="", agent="quant", tool="sql", symbols=task.symbols, kind="numbers",
                          label="SQL on FinSight's quant views", sql=sql, citation=f"SQL: {sql}",
                          text=f"{NOTE}\nSQL: {sql}\n{render(res)}")
            return [ev], ToolCall(agent="quant", tool="sql", input={"question": task.question}, ok=True,
                                  seconds=round(time.time() - t0, 2),
                                  detail={"provider": rep.provider, "model": rep.model, "connection": via,
                                          "rows": len(res.rows), "errors": errors}), llm_calls
    return [], ToolCall(agent="quant", tool="sql", input={"question": task.question}, ok=False,
                        seconds=round(time.time() - t0, 2), error="; ".join(errors) or "no SQL model available"), llm_calls


# --------------------------------------------------------------------------------------------------- ratios --
RATIO_CUES: list[tuple[str, list[str]]] = [
    (r"ebitda", ["ebitda_margin"]),
    (r"margin", ["operating_margin", "net_margin"]),
    (r"\broe\b|return on equity", ["roe"]),
    (r"debt|leverage|\bd/e\b", ["debt_to_equity"]),
    (r"qoq|sequential|quarter[- ]on[- ]quarter", ["revenue_qoq", "net_profit_qoq"]),
    (r"growth|\bgrew\b|yoy|year[- ]on[- ]year|increase|decline|change", ["revenue_yoy", "net_profit_yoy"]),
]
PERCENT = {"operating_margin", "ebitda_margin", "net_margin", "roe", "revenue_yoy", "net_profit_yoy", "ebit_yoy",
           "revenue_qoq", "net_profit_qoq"}
RATIO_NOTE = ("Computed by FinSight's ratio engine from reported figures (consolidated where reported). "
              "operating_margin = EBIT / revenue, with EBIT = profit before tax + finance cost - other income - "
              "exceptional items (the filings have no EBIT line); net_margin = net profit / revenue; roe = net profit / "
              "average equity; *_yoy = change vs the same period a year earlier; *_qoq = change vs the previous quarter. "
              "Revenue and net profit in INR crore.")


def ratio_columns(question: str) -> list[str]:
    cols: list[str] = []
    for pat, cs in RATIO_CUES:
        if re.search(pat, question, re.I):
            cols += [c for c in cs if c not in cols]
    return cols or ["operating_margin", "net_margin", "revenue_yoy"]


def _period(r) -> str:
    return f"FY{int(r.fiscal_year)}" if r.period_type == "annual" else f"Q{int(r.fiscal_quarter)} FY{int(r.fiscal_year)}"


def _cell(col: str, v) -> str:
    if v is None or (isinstance(v, float) and np.isnan(v)):
        return "n/a"
    if col in PERCENT:
        return f"{v * 100:.2f}%"
    if col in ("revenue", "net_profit"):
        return f"{v / 1e7:.2f}"
    return f"{v:.2f}"


def ratios_table(conn: Connection, symbols: list[str], question: str, as_of: date | None) -> tuple[str, int]:
    from finsight.agents.planner import fiscal_years

    on = as_of or date.today()
    df = compute_ratios(facts_frame(conn, on, symbols or None, ["revenue", "net_profit", "profit_before_tax",
                                                                 "finance_cost", "other_income", "exceptional_items",
                                                                 "depreciation", "total_equity", "total_debt"],
                                    consolidated=None))
    if df.empty:
        return "No reported figures for these companies.", 0
    cols = ratio_columns(question)
    for c in cols:
        if c not in df.columns:
            df[c] = np.nan
    years = fiscal_years(question)
    if symbols and len(symbols) <= 5:
        keep = []
        for sym, g in df.groupby("symbol"):
            ann, qtr = g[g.period_type == "annual"], g[g.period_type == "quarter"]
            if years:
                want = set(years) | {y - 1 for y in years}
                keep += [ann[ann.fiscal_year.isin(want)], qtr[qtr.fiscal_year.isin(want)]]
            else:
                keep += [ann.sort_values("fiscal_year").tail(4),
                         qtr.sort_values(["fiscal_year", "fiscal_quarter"]).tail(6)]
        sel = pd.concat(keep)
    else:                                       # peers: one annual row per company
        ann = df[df.period_type == "annual"]
        counts = ann.dropna(subset=["revenue"]).groupby("fiscal_year").size()
        fy = max(years) if years else int(counts[counts >= 0.8 * counts.max()].index.max())
        sel = ann[ann.fiscal_year == fy].sort_values(cols[0], ascending=False)
    shown = ["revenue", "net_profit", *cols]
    lines = [" | ".join(["symbol", "period", *[c if c not in ("revenue", "net_profit") else c + " (INR crore)"
                                               for c in shown]])]
    for r in sel.itertuples():
        lines.append(" | ".join([r.symbol, _period(r), *[_cell(c, getattr(r, c, None)) for c in shown]]))
    return f"{RATIO_NOTE} As known on {on}.\n" + "\n".join(lines), len(sel)


def ratios_tool(conn: Connection, task: Task, as_of: date | None) -> tuple[list[Evidence], ToolCall, list[LLMCall]]:
    t0 = time.time()
    try:
        body, n = ratios_table(conn, task.symbols, task.question, as_of)
    except Exception as e:                       # a tool failure is recorded, never fatal to the answer
        return [], ToolCall(agent="quant", tool="ratios", input={"symbols": task.symbols}, ok=False,
                            seconds=round(time.time() - t0, 2), error=f"{type(e).__name__}: {e}"), []
    ev = Evidence(id="", agent="quant", tool="ratios", symbols=task.symbols, kind="numbers",
                  label=f"ratio engine, as known on {as_of or date.today()}", text=body,
                  citation=f"FinSight ratio engine (finsight/analysis/ratios.py), facts as known on {as_of or date.today()}")
    return [ev], ToolCall(agent="quant", tool="ratios", input={"symbols": task.symbols, "as_of": str(as_of)}, ok=True,
                          seconds=round(time.time() - t0, 2), detail={"rows": n}), []
