"""Read-only SQL over the approved `quant` views (migration 010): the schema prompt and a safe executor.

Used by the text-to-SQL training-pair generator, the SQL eval and (Phase 5) the Quant Agent.

Safety, in layers (any one is enough to stop a write):
  1. static check: exactly one statement, starting with SELECT or WITH, no comment tricks;
  2. READ ONLY transaction, always rolled back;
  3. SET LOCAL ROLE finsight_quant: a NOLOGIN role that can read only schema `quant`;
  4. statement timeout.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from itertools import combinations

from sqlalchemy import text
from sqlalchemy.engine import Connection

ROLE = "finsight_quant"
TIMEOUT_MS = 5000
MAX_ROWS = 200

SCHEMA_PROMPT = """PostgreSQL. Read-only. Query ONLY these views in schema quant.

quant.companies(symbol, name, segment, has_documents)
  -- 26 Indian listed companies. segment: 'IT Services' | 'AI & Engineering' | 'Fintech'.
quant.financials(symbol, metric, period_type, fiscal_year, fiscal_quarter, value, unit, period_end, known_at, source)
  -- one headline figure per company, metric and period. period_type: 'annual' | 'quarter'.
  -- fiscal_year 2026 = FY2026 = April 2025 to March 2026; fiscal_quarter 1 = April-June, ..., 4 = January-March;
  -- fiscal_quarter is NULL for annual rows. value is in INR crore, except eps_basic / eps_diluted (INR per share).
  -- metric: revenue, other_income, total_income, employee_cost, finance_cost, depreciation, total_expenses,
  --   exceptional_items, profit_before_tax, tax_expense, net_profit, net_profit_owners, eps_basic, eps_diluted,
  --   total_assets, total_equity, equity_owners, total_debt, cash_and_equivalents (balance-sheet metrics: annual only).
  -- net_profit = profit for the period; net_profit_owners = profit attributable to owners of the company.
quant.prices(symbol, date, open, high, low, close, adj_close, volume)
  -- daily NSE prices in INR; symbol 'NIFTY_IT' is the NIFTY IT index. Use adj_close for returns.
quant.shareholding(symbol, quarter_end, known_at, promoter_pct, public_pct, employee_trust_pct,
                   promoter_pledged, promoter_ndu, promoter_other_encumbrance)
  -- quarterly shareholding pattern; *_pct in percent; the booleans are the company's declarations.
quant.audit_reports(symbol, period_end, fiscal_year, consolidated, known_at, auditor_firm, opinion)
  -- annual audit reports; opinion 'unmodified' or 'modified' (NULL = not stated).
quant.governance_events(symbol, event_date, event_type, title)
  -- event_type: auditor_appointment, auditor_resignation, auditor_change, auditor_firm_changed,
  --   auditor_firm_renamed, exchange_clarification.
"""

_FORBIDDEN = re.compile(r"(--|/\*|\*/|;\s*\S|\b(insert|update|delete|merge|drop|alter|create|truncate|grant|revoke|copy|"
                        r"call|do|execute|prepare|listen|notify|vacuum|analyze|set|reset|lock|comment|security|"
                        r"set_config|pg_sleep|pg_read|pg_write|pg_terminate|pg_cancel|lo_import|lo_export|dblink)\b)", re.I)


class UnsafeSQL(ValueError):
    pass


@dataclass
class SQLResult:
    columns: list[str]
    rows: list[tuple]
    truncated: bool


def check_sql(sql: str) -> str:
    """Return the statement without a trailing semicolon, or raise UnsafeSQL."""
    s = sql.strip().rstrip(";").strip()
    if not re.match(r"^(select|with)\b", s, re.I):
        raise UnsafeSQL("only a single SELECT (or WITH ... SELECT) is allowed")
    # string literals may legitimately contain words like 'set'; check the code outside them
    code = re.sub(r"'(?:[^']|'')*'", "''", s)
    m = _FORBIDDEN.search(code)
    if m:
        raise UnsafeSQL(f"not allowed: {m.group(0).strip()!r}")
    return s


def run_sql(conn: Connection, sql: str, max_rows: int = MAX_ROWS) -> SQLResult:
    """Run one checked SELECT as finsight_quant in a READ ONLY transaction that is always rolled back.

    ``conn`` must not be inside a transaction; the caller's state is untouched afterwards."""
    s = check_sql(sql)
    with conn.begin() as tx:
        try:
            conn.execute(text("SET TRANSACTION READ ONLY"))
            conn.execute(text(f"SET LOCAL ROLE {ROLE}"))
            conn.execute(text(f"SET LOCAL statement_timeout = {TIMEOUT_MS}"))
            conn.execute(text("SET LOCAL search_path = quant"))
            res = conn.execute(text(s))
            cols = list(res.keys())
            rows = [tuple(r) for r in res.fetchmany(max_rows + 1)]
        finally:
            tx.rollback()
    return SQLResult(cols, rows[:max_rows], len(rows) > max_rows)


def same_result(a: SQLResult, b: SQLResult, tol: float = 0.005) -> bool:
    """Execution match: the same multiset of rows, compared by value (column names and order ignored).
    Numbers match within a relative tolerance, so 12.3456 and round(12.3456, 2) agree."""
    def norm(v):
        if v is None:
            return None
        try:
            return float(v)
        except (TypeError, ValueError):
            return str(v).strip().lower()

    def eq(x, y):
        if isinstance(x, float) and isinstance(y, float):
            return abs(x - y) <= tol * max(1.0, abs(x), abs(y))
        return x == y

    if len(a.rows) != len(b.rows) or (a.rows and len(a.rows[0]) != len(b.rows[0])):
        return False
    ra = sorted((tuple(sorted(map(norm, r), key=repr)) for r in a.rows), key=repr)
    rb = sorted((tuple(sorted(map(norm, r), key=repr)) for r in b.rows), key=repr)
    return all(all(eq(x, y) for x, y in zip(p, q)) for p, q in zip(ra, rb))


def contains_result(gold: SQLResult, pred: SQLResult, tol: float = 0.005, max_width: int = 8) -> bool:
    """Lenient execution match: `unit` columns are ignored in both, and the prediction may carry extra columns
    (more information is not wrong); some choice of its columns must give exactly the gold rows (same_result).
    A prediction that leaves out a gold column (e.g. the value, or the company in a "which company" question) fails."""
    def drop_unit(r: SQLResult) -> SQLResult:
        keep = [i for i, c in enumerate(r.columns) if c.lower() != "unit"]
        return SQLResult([r.columns[i] for i in keep], [tuple(row[i] for i in keep) for row in r.rows], r.truncated)

    g, p = drop_unit(gold), drop_unit(pred)
    if len(g.rows) != len(p.rows) or len(p.columns) < len(g.columns):
        return False
    if len(p.columns) > max_width:
        return same_result(g, p, tol)
    for cols in combinations(range(len(p.columns)), len(g.columns)):
        sub = SQLResult([p.columns[i] for i in cols], [tuple(row[i] for i in cols) for row in p.rows], p.truncated)
        if same_result(g, sub, tol):
            return True
    return False


def schema_prompt() -> str:
    """SCHEMA_PROMPT plus the company list (symbol: name), from config/companies.yaml.

    This exact text is the system prompt in training (notebooks/text_to_sql_qlora.ipynb) and in evaluation, so
    changing it means regenerating the notebook's data file. The universe is final (CLAUDE.md section 4)."""
    import yaml

    from finsight.config import CONFIG_DIR

    cos = yaml.safe_load((CONFIG_DIR / "companies.yaml").read_text(encoding="utf-8"))["companies"]
    lines = [f"  {c['symbol']}: {c['name']} ({c['segment']})" for c in cos]
    return (SCHEMA_PROMPT + "\nCompanies (symbol: name (segment)):\n" + "\n".join(lines) +
            "\n\nAnswer with one PostgreSQL SELECT statement and nothing else.")
