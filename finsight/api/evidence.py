"""Evidence viewer: show a cited PDF page with the answer's figures highlighted on it.

A chat answer that says "revenue rose to 1,78,650 crore [R2]" links to page N of a report. This module goes one
step further: it renders that page as an image and marks every word on it whose value is one of the figures the
answer attributes to [R2], so a reader can check the number against the filing at a glance.

    cited_figures(answer_text)          -> {"R2": ["178650", "9.61"], ...}   (which figures each source backs)
    page_png(pdf, page, values)         -> (PNG bytes, number of highlighted words)

Matching is by value, not by spelling, so "1,78,650" in the answer finds "178,650" or "(1,78,650)" on the page.
Figures the answer computed (a growth rate, a ratio) are not on the page and are simply not highlighted.
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from pathlib import Path

from finsight.rag.figures import figures

_CITE = re.compile(r"\[((?:[QRM]\d+)(?:\s*[,;]\s*[QRM]\d+)*)\]")
_SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z(\"'₹*-])|\n+")
MAX_VALUES = 12


def cited_figures(text: str) -> dict[str, list[str]]:
    """For each cited source id, the strong figures written in the sentences that cite it (in order, no repeats)."""
    out: dict[str, list[str]] = {}
    for sentence in _SENTENCE.split(text or ""):
        ids = [i.strip() for m in _CITE.finditer(sentence) for i in re.split(r"[,;]", m.group(1))]
        if not ids:
            continue
        values = [str(f.value) for f in figures(_CITE.sub(" ", sentence)) if f.strong]
        for i in ids:
            bucket = out.setdefault(i, [])
            bucket.extend(v for v in values if v not in bucket)
    return out


def parse_values(raw: str | None) -> set[Decimal]:
    vals: set[Decimal] = set()
    for part in (raw or "").split(",")[:MAX_VALUES]:
        try:
            d = Decimal(part.strip()).normalize()
        except (InvalidOperation, ValueError):
            continue
        if d.is_finite():
            vals.add(d.quantize(Decimal(1)) if d == d.to_integral_value() else d)
    return vals


def _word_values(word: str) -> set[Decimal]:
    from finsight.rag.layout import clean, decode_calibri

    return {f.value for f in figures(decode_calibri(clean(word)), keep_years=True)}


def page_png(pdf: Path, page: int, values: set[Decimal], dpi: int = 110) -> tuple[bytes, int]:
    """Render page ``page`` (1-based) with every word whose value is in ``values`` highlighted."""
    import pymupdf as fitz

    with fitz.open(pdf) as doc:
        if not 1 <= page <= doc.page_count:
            raise IndexError(f"{pdf.name} has {doc.page_count} pages")
        p = doc[page - 1]
        hits = 0
        if values:
            for x0, y0, x1, y1, word, *_ in p.get_text("words"):
                if _word_values(word) & values:
                    annot = p.add_highlight_annot(fitz.Rect(x0, y0, x1, y1))
                    annot.set_colors(stroke=(1.0, 0.85, 0.1))
                    annot.update()
                    hits += 1
        png = p.get_pixmap(dpi=dpi).tobytes("png")       # the document itself is never saved
    return png, hits
