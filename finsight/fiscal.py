"""Indian fiscal calendar helpers.

FY2026 runs 1 Apr 2025 .. 31 Mar 2026.
Q1 = Apr–Jun, Q2 = Jul–Sep, Q3 = Oct–Dec, Q4 = Jan–Mar.
"""

from __future__ import annotations

import calendar
from datetime import date


def fiscal_year_of(d: date) -> int:
    return d.year + 1 if d.month >= 4 else d.year


def fiscal_quarter_of(d: date) -> int:
    return ((d.month - 4) % 12) // 3 + 1


def period_bounds(fiscal_year: int, fiscal_quarter: int | None = None) -> tuple[date, date]:
    """(first day, last day) of a fiscal year, or of one quarter in it."""
    if fiscal_quarter is None:
        return date(fiscal_year - 1, 4, 1), date(fiscal_year, 3, 31)
    if fiscal_quarter not in (1, 2, 3, 4):
        raise ValueError(f"fiscal_quarter must be 1-4, got {fiscal_quarter}")
    start_month = 4 + 3 * (fiscal_quarter - 1)  # 4, 7, 10, 13
    year = fiscal_year - 1 if start_month <= 12 else fiscal_year
    start_month = (start_month - 1) % 12 + 1
    end_month = start_month + 2
    return date(year, start_month, 1), date(year, end_month, calendar.monthrange(year, end_month)[1])


def previous_quarter(fiscal_year: int, fiscal_quarter: int) -> tuple[int, int]:
    return (fiscal_year - 1, 4) if fiscal_quarter == 1 else (fiscal_year, fiscal_quarter - 1)


def label(fiscal_year: int, fiscal_quarter: int | None = None) -> str:
    return f"FY{fiscal_year}" + (f" Q{fiscal_quarter}" if fiscal_quarter else "")
