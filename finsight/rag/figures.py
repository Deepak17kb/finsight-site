"""Figures in text: find them, normalise them, compare them.

Used by the eval's soft metric now and by the Verifier later ("every number in the
draft must match a tool output").
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal

_FIG = re.compile(
    r"(?<![\w.,])"
    r"(?P<pre>₹|Rs\.?|INR|US\$|USD|\$|€|£)?\s?"
    r"(?P<sign>[(\-–−])?\s?(?P<pre2>₹|\$)?"
    r"(?P<num>\d{1,3}(?:,\d{2,3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
    r"(?P<post>\s?(?:%|per ?cent|percentage points?|pp\b|bps\b|basis points?))?", re.I)


# Numbers that are not figures: dates, year ranges, ordinals, and the 97 in a company's name.
_MON = r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\.?"
_NOT_FIGURES = re.compile(
    rf"\b{_MON}\s+\d{{1,2}}(?:st|nd|rd|th)?\b(?!\s?%)|\b\d{{1,2}}(?:st|nd|rd|th)?\s+(?:of\s+)?{_MON}\b"
    r"|\b(?:19|20)\d{2}\s?[-–/]\s?(?:\d{4}|\d{2})\b(?![,.]\d)|\b\d{1,3}(?:st|nd|rd|th)\b|\bOne\s+97\b", re.I)


@dataclass(frozen=True)
class Figure:
    value: Decimal          # absolute value, trailing zeros removed
    marked: bool            # carries a currency, percent, decimal point or thousands comma

    @property
    def strong(self) -> bool:
        """Specific enough to compare on its own: marked, or 3+ digits."""
        return self.marked or len(self.value.as_tuple().digits) >= 3


def _norm(num: str) -> Decimal:
    d = Decimal(num.replace(",", "")).normalize()
    return d.quantize(Decimal(1)) if d == d.to_integral_value() else d


def figures(text: str, keep_years: bool = False) -> list[Figure]:
    """Figures in reading order. Period labels (FY2026, Q1, H1) and bare years are skipped."""
    out = []
    text = _NOT_FIGURES.sub(" ", text)
    for m in _FIG.finditer(text):
        num = m.group("num")
        marked = bool(m.group("pre") or m.group("pre2") or m.group("post") or "." in num or "," in num)
        if not keep_years and not marked and re.fullmatch(r"(?:19|20)\d{2}", num):
            continue
        out.append(Figure(_norm(num), marked))
    return out


@dataclass(frozen=True)
class Span:
    figure: Figure
    start: int
    end: int
    percent: bool           # written with %, per cent, pp or bps
    negative: bool          # written with a minus sign or in brackets


def figure_spans(text: str) -> list[Span]:
    """figures() with positions in ``text`` (the Verifier needs the words around each figure). Bare years skipped."""
    blanked = _NOT_FIGURES.sub(lambda m: " " * len(m.group()), text)
    out = []
    for m in _FIG.finditer(blanked):
        num = m.group("num")
        marked = bool(m.group("pre") or m.group("pre2") or m.group("post") or "." in num or "," in num)
        if not marked and re.fullmatch(r"(?:19|20)\d{2}", num):
            continue
        out.append(Span(Figure(_norm(num), marked), m.start(), m.end(), bool(m.group("post")), bool(m.group("sign"))))
    return out


def figure_set(text: str) -> tuple[set[Decimal], set[Decimal]]:
    """(all values, values that appear with a mark) in a passage, for matching."""
    f = figures(text, keep_years=True)
    return {x.value for x in f}, {x.value for x in f if x.marked}


def found(fig: Figure, passages: list[tuple[set[Decimal], set[Decimal]]], *, strict: bool = True) -> bool:
    """Is this figure in any passage? With ``strict``, a short figure ("43") must appear marked
    ("43.00", "₹43"), because a bare two-digit match is usually a coincidence."""
    short = strict and len(fig.value.as_tuple().digits) < 3 and "." not in str(fig.value)
    return any(fig.value in (marked if short else every) for every, marked in passages)
