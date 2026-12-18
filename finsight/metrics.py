"""Canonical metric names for financial_facts.

Every loader (XBRL, PDF, yfinance) maps its source labels onto these names so
facts from different sources can be cross-checked. Flow metrics cover a
period; stock (balance-sheet) metrics are measured at the period end.
"""

from __future__ import annotations

FLOW_METRICS: dict[str, str] = {
    "revenue": "Revenue from operations",
    "other_income": "Other income",
    "total_income": "Total income",
    "employee_cost": "Employee benefit expense",
    "total_expenses": "Total expenses",
    "ebitda": "Earnings before interest, tax, depreciation and amortisation",
    "depreciation": "Depreciation and amortisation expense",
    "ebit": "Earnings before interest and tax (operating profit)",
    "finance_cost": "Finance costs",
    "exceptional_items": "Exceptional items before tax (signed; losses negative)",
    "profit_before_tax": "Profit before tax",
    "tax_expense": "Total tax expense",
    "net_profit": "Profit for the period",
    "net_profit_owners": "Profit attributable to owners of the parent",
    "eps_basic": "Basic EPS (INR per share)",
    "eps_diluted": "Diluted EPS (INR per share)",
    "operating_cash_flow": "Net cash from operating activities",
    "capex": "Purchase of property, plant, equipment and intangibles",
}

STOCK_METRICS: dict[str, str] = {
    "total_assets": "Total assets",
    "total_equity": "Total equity",
    "equity_owners": "Equity attributable to owners of the parent",
    "total_debt": "Borrowings (current + non-current)",
    "cash_and_equivalents": "Cash and cash equivalents",
    "shares_outstanding": "Equity shares outstanding",
}

ALL_METRICS: dict[str, str] = {**FLOW_METRICS, **STOCK_METRICS}

# Units: monetary metrics in INR (absolute rupees, not crore); EPS in INR/share;
# shares_outstanding in shares.
UNITS: dict[str, str] = {m: "INR" for m in ALL_METRICS} | {
    "eps_basic": "INR/share",
    "eps_diluted": "INR/share",
    "shares_outstanding": "shares",
}
