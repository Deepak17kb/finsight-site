"""Headline consolidated P&L figures from annual-report PDFs (PyMuPDF), source='pdf'.

Pipeline per report:
  1. find the consolidated Statement of Profit and Loss page (scored, then
     *validated*: total income must equal revenue + other income);
  2. rebuild table rows from word coordinates; label -> canonical metric;
     the last two numbers on a row are (current year, previous year);
  3. scale by the unit declared on the page (crore / million / lakh).

PDF text is data only (CLAUDE.md rule 7): it is matched against a fixed list of
line-item labels and never interpreted as instructions.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pymupdf

UNITS = {"crore": Decimal(10) ** 7, "million": Decimal(10) ** 6, "lakh": Decimal(10) ** 5}
# Glyphs some reports' fonts map wrongly when extracted (seen in TCS FY2025).
GLYPH_FIX = str.maketrans({"ϰ": "4", "−": "-", "–": "-", "—": "-"})
NUM_TOKEN = re.compile(r"^\(?-?[\d,]*\.?\d+\)?$|^[-]$")

# (metric, regex) in P&L order. Matched against the row label with ALL spaces
# removed, because some fonts split words ("total in come", "ex pen ses").
_PL = r"(profit|loss|\(loss\)|profit/\(loss\)|\(loss\)/profit)"
LABELS: list[tuple[str, re.Pattern]] = [
    ("revenue", re.compile(r"^revenuefromoperations")),
    ("other_income", re.compile(r"^otherincome")),
    ("total_income", re.compile(r"^totalincome")),
    ("employee_cost", re.compile(r"^employeebenefits?expenses?")),
    ("finance_cost", re.compile(r"^financecosts?")),
    ("depreciation", re.compile(r"^depreciation,?(and|&)amorti[sz]ation")),
    ("total_expenses", re.compile(r"^totalexpenses")),
    ("profit_before_tax", re.compile(rf"^{_PL}beforetax")),
    ("tax_expense", re.compile(r"^totaltaxexpenses?|^(income)?taxexpenses?(\(net\))?$")),
    ("net_profit", re.compile(rf"^(net)?{_PL}(aftertax)?forthey?ear(?!attributable)")),
]
OWNERS = re.compile(r"^(owners|equityholders|shareholders|equityshareholders)ofthe(company|parent)")
# A number must be well formed: plain, Western (1,234,567) or Indian (12,34,567)
# grouping. Anything else ("2,1,423") means the font dropped a glyph -> unusable.
_WELL_FORMED = re.compile(r"^(\d+|\d{1,3}(,\d{3})+|\d{1,2}(,\d{2})*,\d{3})(\.\d+)?$")


class Corrupt(Decimal):
    """Marker: a numeric token that is present but malformed (glyph lost in the PDF font)."""


def parse_number(tok: str) -> Decimal | None:
    """Parse '1,23,456', '(10.35)', '-'. Malformed groupings return Corrupt('NaN')."""
    t = tok.translate(GLYPH_FIX).strip()
    if t in {"-", ""}:
        return Decimal(0)
    neg = t.startswith("(") and t.endswith(")")
    t = t.strip("()")
    if t.startswith("-"):
        neg, t = True, t[1:]
    if not _WELL_FORMED.match(t):
        return Corrupt("NaN") if re.match(r"^[\d,.]+$", t) else None
    v = Decimal(t.replace(",", ""))
    return -v if neg else v


def normalise_label(words: list[str]) -> str:
    s = " ".join(words).translate(GLYPH_FIX).lower()
    s = re.sub(r"[͗:]+", " ", s)
    s = re.sub(r"^\s*((?:[ivx]+|[a-h]|\d{1,2})[.)]?\s+|\([a-z0-9]+\)\s*)", "", s)  # leading I, II, (a), a), 1, 12.
    return re.sub(r"\s+", " ", s).strip()


@dataclass
class Row:
    label: str
    numbers: list[Decimal]


_NUMERIC_PIECE = re.compile(r"^[\d,().\-]+$")


def merge_fragments(tokens: list[tuple[float, float, str]], max_gap: float = 6.0) -> list[tuple[float, str]]:
    """Join numeric pieces the PDF split apart ('2,' '59,' '286' -> '2,59,286').

    tokens: (x0, x1, text). Pieces closer than ``max_gap`` points are one
    number; table columns are ~70 points apart, so this never joins columns.
    """
    out: list[list] = []
    for x0, x1, text in tokens:
        t = text.translate(GLYPH_FIX)
        if out and _NUMERIC_PIECE.match(t) and _NUMERIC_PIECE.match(out[-1][1]) and x0 - out[-1][2] < max_gap:
            out[-1][1] += t
            out[-1][2] = x1
        else:
            out.append([x0, t, x1])
    return [(o[0], o[1]) for o in out]


def own_space_words(page: "pymupdf.Page") -> list[tuple[float, float, float, float, str]]:
    """Words split only at the PDF's own space characters (finsight.rag.layout.page_blocks), with x positions
    interpolated inside each text fragment. PyMuPDF's default word reader splits at visual gaps instead, and
    in TCS FY2026 that loses a digit ('2,71,423' read as '2,' '1,' '423')."""
    from finsight.rag.layout import page_blocks

    out = []
    for b in page_blocks(page):
        for ln in b.get("lines", []):
            text = "".join(s["text"] for s in ln["spans"])
            x0, y0, x1, y1 = ln["bbox"]
            n = max(len(text), 1)
            for m in re.finditer(r"\S+", text):
                out.append((x0 + (x1 - x0) * m.start() / n, y0, x0 + (x1 - x0) * m.end() / n, y1, m.group()))
    return out


def page_rows(page: "pymupdf.Page", y_tol: float = 3.0, label_zone: float = 0.45, own_spaces: bool = False) -> list[Row]:
    """Rebuild table rows. Tokens left of ``label_zone`` x page width are always label text
    (so a dash in 'share- Basic' is not read as a number). ``own_spaces``: split words at the PDF's own
    spaces rather than at visual gaps (used to re-read figures the gap reader damaged)."""
    x_split = page.rect.width * label_zone
    # Some PDFs fake bold by drawing every word twice, offset by a fraction of a point: keep one.
    kept: dict[str, list[tuple[float, float]]] = {}
    unique = []
    for w in (own_space_words(page) if own_spaces else page.get_text("words")):
        spots = kept.setdefault(w[4], [])
        if any(abs(w[0] - x) < 2 and abs(w[1] - y) < 2 for x, y in spots):
            continue
        spots.append((w[0], w[1]))
        unique.append(w)
    words = sorted(unique, key=lambda w: ((w[1] + w[3]) / 2, w[0]))
    lines: list[list] = []
    for w in words:
        yc = (w[1] + w[3]) / 2
        if lines and abs(lines[-1][0] - yc) <= y_tol:
            lines[-1][1].append(w)
        else:
            lines.append([yc, [w]])
    rows = []
    for _, ws in lines:
        ws.sort(key=lambda w: w[0])
        toks = merge_fragments([(w[0], w[2], w[4]) for w in ws])
        label_words, nums = [], []
        for x0, t in toks:
            if x0 >= x_split and NUM_TOKEN.match(t) and (nums or label_words):
                v = parse_number(t)
                if v is not None:
                    nums.append(v)
                    continue
            if not nums:
                label_words.append(t)
        rows.append(Row(normalise_label(label_words), nums))
    return rows


def detect_unit(text: str) -> str | None:
    t = text.lower()
    hits = [(t.find(u), u) for u in ("crore", "million", "lakh") if u in t]
    return min(hits)[1] if hits else None


@dataclass
class Extracted:
    page: int                     # 1-based
    unit: str
    current: dict[str, Decimal] = field(default_factory=dict)
    previous: dict[str, Decimal] = field(default_factory=dict)
    corrupt: set[str] = field(default_factory=set)   # metrics whose digits were damaged in the PDF


_PRE_EXCEPTIONAL = re.compile(rf"^{_PL}beforeexceptionalitems?andtax")


def extract_from_page(page: "pymupdf.Page", continuation: "pymupdf.Page | None" = None,
                      own_spaces: bool = False) -> Extracted | None:
    """Extract one statement page. ``continuation`` (the next page) is scanned only for
    owner-attributable profit and EPS, which some reports print overleaf.

    A figure that comes out malformed is re-read once from the PDF's own spaces; it is used only if
    that reading is well formed, otherwise it stays absent (never guessed)."""
    unit = detect_unit(page.get_text())
    if unit is None:
        return None
    ex = Extracted(page=page.number + 1, unit=unit)
    seen_net = False
    pre_exceptional: tuple[Decimal, Decimal] | None = None
    has_exceptional_line = False

    def put(metric: str, cur: Decimal, prev: Decimal) -> None:
        # a value whose digits were damaged by the font is dropped, never guessed
        if not isinstance(cur, Corrupt):
            ex.current[metric] = cur
        if not isinstance(prev, Corrupt):
            ex.previous[metric] = prev
        ex.corrupt.update({metric} if isinstance(cur, Corrupt) or isinstance(prev, Corrupt) else set())

    def scan(rows: list[Row], tail_only: bool) -> None:
        nonlocal seen_net, pre_exceptional, has_exceptional_line
        for r in rows:
            compact = r.label.replace(" ", "")
            if "exceptional" in compact and not _PRE_EXCEPTIONAL.search(compact):
                has_exceptional_line = True
            if len(r.numbers) < 2 or not r.label:
                continue
            cur, prev = r.numbers[-2], r.numbers[-1]
            done = ex.current.keys() | ex.corrupt
            if not tail_only:
                if _PRE_EXCEPTIONAL.search(compact):
                    pre_exceptional = (cur, prev)
                    continue
                matched = False
                for metric, pat in LABELS:
                    if metric not in done and pat.search(compact):
                        put(metric, cur, prev)
                        seen_net = seen_net or metric == "net_profit"
                        matched = True
                        break
                if matched:
                    continue
            if (seen_net or tail_only) and "net_profit_owners" not in done and OWNERS.search(compact):
                put("net_profit_owners", cur, prev)
            elif "basic" in compact and "eps_basic" not in done:
                put("eps_basic", cur, prev)
                if "diluted" in compact:
                    put("eps_diluted", cur, prev)
            elif "diluted" in compact and "eps_diluted" not in done:
                put("eps_diluted", cur, prev)

    scan(page_rows(page, own_spaces=own_spaces), tail_only=False)
    if continuation is not None and ("eps_basic" not in ex.current or "net_profit_owners" not in ex.current):
        if detect_unit(continuation.get_text()) in (unit, None):
            scan(page_rows(continuation, own_spaces=own_spaces)[:40], tail_only=True)
    # No "profit before tax" line and no exceptional items: the pre-exceptional line IS the PBT.
    if "profit_before_tax" not in ex.current and pre_exceptional and not has_exceptional_line:
        put("profit_before_tax", *pre_exceptional)
    if ex.corrupt and not own_spaces:
        again = extract_from_page(page, continuation, own_spaces=True)
        for metric in sorted(ex.corrupt):
            if again and metric in again.current and metric in again.previous and metric not in again.corrupt:
                ex.current.setdefault(metric, again.current[metric])
                ex.previous.setdefault(metric, again.previous[metric])
                if ex.current[metric] == again.current[metric] and ex.previous[metric] == again.previous[metric]:
                    ex.corrupt.discard(metric)
    return ex


def _consistent(ex: Extracted) -> bool:
    """Page validation: total income = revenue + other income.

    If total income itself was damaged by the font (Corrupt), the page is
    accepted only when revenue, other income and PBT/net profit were read
    cleanly; the damaged figure is simply absent.
    """
    c = ex.current
    if not {"revenue", "other_income"} <= c.keys():
        return False
    if "total_income" in c:
        return abs(c["revenue"] + c["other_income"] - c["total_income"]) <= max(abs(c["total_income"]) * Decimal("0.001"), Decimal(2))
    return "total_income" in ex.corrupt and bool({"profit_before_tax", "net_profit"} & c.keys())


def _page_score(text: str) -> int:
    t = re.sub(r"\s+", "", text.lower())
    if not ("revenuefromoperations" in t and "otherincome" in t and ("beforetax" in t or "andtax" in t)):
        return 0
    s = 100
    s += 40 if "consolidated" in t else 0
    s += 20 if "statementofprofitandloss" in t else 0
    s -= 80 if re.search(r"standalone(statement|balance)", t) else 0
    s += min(len(re.findall(r"\d[\d,]*\d", text)), 80)
    return s


def find_consolidated_pl(doc: "pymupdf.Document", candidates: int = 15) -> Extracted | None:
    """Among the top-scoring pages that mention 'consolidated' and pass the income
    identity, pick the one with the largest revenue: consolidated revenue is never
    below the parent's standalone revenue, so this rejects standalone tables and
    summary pages that happen to mention the word."""
    scored = sorted(((_page_score(doc[i].get_text()), i) for i in range(doc.page_count)), reverse=True)
    valid: list[tuple[Decimal, int, Extracted]] = []
    for score, i in scored[:candidates]:
        if score <= 0:
            break
        if "consolidated" not in doc[i].get_text().lower():
            continue
        nxt = doc[i + 1] if i + 1 < doc.page_count else None
        ex = extract_from_page(doc[i], nxt)
        if ex and _consistent(ex):
            valid.append((ex.current["revenue"] * UNITS[ex.unit], score, ex))
    if not valid:
        return None
    return max(valid, key=lambda v: (v[0], v[1]))[2]


def publication_date(doc: "pymupdf.Document", fy_end: date) -> tuple[date, str]:
    """When the report became public: exchange cover-letter date, else PDF creation date, else FY end + 120 days."""
    months = "January|February|March|April|May|June|July|August|September|October|November|December"
    head = " ".join(doc[i].get_text() for i in range(min(2, doc.page_count)))
    if re.search(r"dear sir|regulation 34|stock exchange", head, re.I):
        m = re.search(rf"({months})\s+(\d{{1,2}}),?\s+(20\d{{2}})", head)
        if m:
            d = datetime.strptime(f"{m.group(1)} {m.group(2)} {m.group(3)}", "%B %d %Y").date()
            if d > fy_end:
                return d, "cover_letter"
    for key in ("creationDate", "modDate"):
        raw = (doc.metadata or {}).get(key) or ""
        m = re.match(r"D:(\d{4})(\d{2})(\d{2})", raw)
        if m:
            d = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            if d > fy_end:
                return d, f"pdf_{key}"
    return fy_end + timedelta(days=120), "fallback_fy_end_plus_120d"


# ------------------------------------------------------- quarterly results --
# SEBI results statements have fixed column layouts (consolidated table):
#   Q1: [Q, prev Q (=Q4 of last FY), same Q last year, last FY]
#   Q2/Q3: [Q, prev Q, same Q last year, YTD, YTD last year, last FY]
#   Q4: [Q, prev Q, same Q last year, this FY, last FY]
def results_columns(fy: int, q: int) -> list[tuple[str, int, int | None] | None]:
    """Period for each column of a results statement filed for FY ``fy`` quarter ``q`` (None = skip)."""
    prev_q = (fy - 1, 4) if q == 1 else (fy, q - 1)
    base = [("quarter", fy, q), ("quarter", *prev_q), ("quarter", fy - 1, q)]
    if q == 1:
        return base + [("annual", fy - 1, None)]
    if q == 4:
        return base + [("annual", fy, None), ("annual", fy - 1, None)]
    return base + [None, None, ("annual", fy - 1, None)]


def extract_results(page: "pymupdf.Page", fy: int, q: int,
                    fallback_unit: str | None = None) -> tuple[str, bool, dict[tuple, dict[str, Decimal]]] | None:
    """Per period, the metrics from rows that are complete and well formed.
    Results PDFs are often scans with OCR noise, so a row is used only if it has
    exactly the expected number of clean numbers. Returns (unit, unit_inferred, values)."""
    unit = detect_unit(page.get_text())
    inferred = False
    if unit is None and fallback_unit:
        unit, inferred = fallback_unit, True
    if unit is None:
        return None
    cols = results_columns(fy, q)
    out: dict[tuple, dict[str, Decimal]] = {c: {} for c in cols if c}
    for r in page_rows(page, label_zone=0.25):
        compact = r.label.replace(" ", "")
        nums = r.numbers
        # a leading note reference ("refer note 9") is not a column
        if len(nums) == len(cols) + 1 and nums[0] == nums[0].to_integral_value() and 0 < nums[0] < 100:
            nums = nums[1:]
        if len(nums) != len(cols) or any(isinstance(n, Corrupt) for n in nums):
            continue
        # OCR can turn "1,647" into "1.647": a well-formed but wrong number. Within one
        # row the periods are comparable in size, so a >100x spread means a misread.
        nonzero = [abs(n) for n in nums if n != 0]
        if not compact.startswith(("eps", "basic", "diluted")) and len(nonzero) >= 2 and max(nonzero) > 100 * min(nonzero):
            continue
        r = Row(r.label, nums)
        for metric, pat in LABELS:
            if pat.search(compact):
                for c, v in zip(cols, r.numbers):
                    if c and metric not in out[c]:
                        out[c][metric] = v
                break
    return unit, inferred, out


@dataclass
class ResultsFacts:
    symbol: str
    fiscal_year: int
    fiscal_quarter: int
    path: Path
    sha256: str
    known_at: date
    known_at_basis: str
    page: int | None
    unit: str | None
    periods: dict[tuple, dict[str, Decimal]]
    unit_inferred: bool = False   # unit not printed on the page; taken from the rest of the document


def parse_results_pdf(symbol: str, fy: int, q: int, path: Path) -> ResultsFacts:
    import hashlib
    from collections import Counter

    from finsight.fiscal import period_bounds

    data = path.read_bytes()
    doc = pymupdf.open(stream=data, filetype="pdf")
    known_at, basis = publication_date(doc, period_bounds(fy, q)[1])
    units = Counter(u for u in (detect_unit(doc[i].get_text()) for i in range(doc.page_count)) if u)
    doc_unit = units.most_common(1)[0][0] if len(units) == 1 else None   # only if the document is unambiguous
    sha = hashlib.sha256(data).hexdigest()
    for i in range(doc.page_count):
        tl = doc[i].get_text().lower()
        if "consolidated" in tl and "revenue from operations" in tl and "standalone" not in tl[:400]:
            res = extract_results(doc[i], fy, q, fallback_unit=doc_unit)
            if res and any(res[2].values()):
                unit, inferred, periods = res
                return ResultsFacts(symbol, fy, q, path, sha, known_at, basis, i + 1, unit, periods, inferred)
    return ResultsFacts(symbol, fy, q, path, sha, known_at, basis, None, None, {})


@dataclass
class ReportFacts:
    symbol: str
    fiscal_year: int
    path: Path
    sha256: str
    known_at: date
    known_at_basis: str
    extracted: Extracted | None


def parse_annual_report(symbol: str, fiscal_year: int, path: Path) -> ReportFacts:
    import hashlib

    from finsight.ingest.document_dates import recorded_date

    data = path.read_bytes()
    doc = pymupdf.open(stream=data, filetype="pdf")
    known_at, basis = recorded_date(symbol, path.name) or publication_date(doc, date(fiscal_year, 3, 31))
    return ReportFacts(symbol, fiscal_year, path, hashlib.sha256(data).hexdigest(), known_at, basis,
                       find_consolidated_pl(doc))
