"""Page reading for RAG: text fragments, clean joining, and tables as structured rows.

Everything here is geometry and text only; it knows nothing about companies or
questions. Design notes: docs/decisions.md ADR-009.

What it has to survive (all seen in the real reports):
- letter-spaced fonts ("C onsol i d ated") -> use the PDF's own space characters;
- a visual line split into fragments with the real spaces at the fragment edges
  ("becoming the worl" + "d's best") -> join fragments raw, never strip first;
- Calibri embedded without a ToUnicode map -> decode glyph ids (calibri_glyphs.json);
- fake bold (every string drawn twice), zero-width characters, dot leaders;
- borderless financial tables -> rebuilt from row baselines and numeric columns.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import pymupdf

MAX_MEAN_TOKEN = 11.0        # mean token length above this = page has no real spaces
DAMAGED_MIN_GLYPHS = 20      # a document is "damaged Calibri" if it has this many glyph-id digits
_INHIBIT = pymupdf.TEXTFLAGS_DICT | pymupdf.TEXT_INHIBIT_SPACES
_RUPEE = {chr(0x0F24): chr(0x20B9)}       # rupee glyph in TCS FY2025's display font
_ZERO_WIDTH = dict.fromkeys((0x200B, 0x200C, 0x200D, 0x2060, 0xFEFF))        # all -> None
# One-character ligatures and look-alikes: the embedder treats a word containing one as unknown.
_LIGATURES = str.maketrans({chr(0xFB00): "ff", chr(0xFB01): "fi", chr(0xFB02): "fl", chr(0xFB03): "ffi",
                            chr(0xFB04): "ffl", chr(0xFB05): "st", chr(0xFB06): "st", chr(0x2011): "-", chr(0x2010): "-"})
_GLYPH_DIGIT = re.compile(f"[{chr(0x3EC)}-{chr(0x3F5)}]")


# --------------------------------------------------------------- characters --
@lru_cache(maxsize=1)
def calibri_table() -> dict[int, str]:
    raw = json.loads((Path(__file__).parent / "calibri_glyphs.json").read_text(encoding="utf-8"))
    table = {int(k, 16): v for k, v in raw["glyphs"].items()}
    # control-code glyph ids that are unambiguous (space and capital letters)
    table.update({3: " ", 4: "A", 17: "B", 18: "C", 24: "D", 28: "E"})
    return table


def decode_calibri(text: str) -> str:
    """Decode glyph ids left in text by a Calibri font that has no ToUnicode map.

    ASCII is left alone (it may be genuine). The one exception is '^' before a
    letter: it is glyph id 94 = 'S' and never appears as a real character there.
    """
    out = text.translate(calibri_table())
    return re.sub(r"\^(?=[A-Za-z])", "S", out)


def clean(text: str) -> str:
    """Remove characters that are not content. Keeps spaces (they carry word breaks)."""
    t = text.translate(_ZERO_WIDTH).translate(_LIGATURES).replace(chr(0xA0), " ")
    t = re.sub(chr(0xAD) + r"\s*$", "-", t).replace(chr(0xAD), "")       # soft hyphen: real only at a line end
    t = re.sub(r"`(?=\s?(?:[0-9(]|crore|million|lakh|in ))", chr(0x20B9), t)        # rupee sign drawn as a backtick
    t = re.sub(r"\(H (?=crore)", "(" + chr(0x20B9) + " ", t)
    t = "".join(c if c >= " " or c in "\t\n" else " " for c in t)
    return re.sub(r"([._\-–—])(?:\s?\1){3,}", " ", t)         # dot leaders, rules


# ---------------------------------------------------------------- fragments --
@dataclass(slots=True)
class Frag:
    text: str
    x0: float
    y0: float
    x1: float
    y1: float
    size: float
    bold: bool
    page: int
    block: int
    top: bool
    bottom: bool
    rotated: bool = False
    heading: bool = False          # set by the chunker; headings are never table cells

    @property
    def yc(self) -> float:
        return (self.y0 + self.y1) / 2


def page_blocks(page: pymupdf.Page) -> list[dict]:
    """Text blocks using the PDF's own spaces; gap-based spacing only if a page has none."""
    inhibit = page.get_text("dict", flags=_INHIBIT)["blocks"]
    toks = [t for b in inhibit for ln in b.get("lines", []) for sp in ln["spans"] for t in sp["text"].split()]
    if toks and sum(len(t) for t in toks) / len(toks) > MAX_MEAN_TOKEN:
        return page.get_text("dict")["blocks"]
    return inhibit


def read_frags(doc: pymupdf.Document, margin: float = 0.12) -> list[Frag]:
    """Every text fragment of the document in content order, decoded and de-duplicated."""
    raw: list[tuple[int, float, float, dict, dict]] = []
    damaged_glyphs = 0
    for pno in range(doc.page_count):
        page = doc[pno]
        for b in page_blocks(page):
            for ln in b.get("lines", []):
                raw.append((pno + 1, page.rect.height or 1.0, page.rect.width or 1.0, b, ln))
                for s in ln["spans"]:
                    if "Calibri" in s["font"]:
                        damaged_glyphs += len(_GLYPH_DIGIT.findall(s["text"]))
    damaged = damaged_glyphs >= DAMAGED_MIN_GLYPHS

    frags: list[Frag] = []
    seen: dict[tuple[int, str], list[tuple[float, float]]] = {}
    for page_no, h, _w, b, ln in raw:
        spans = ln["spans"]
        text = "".join(decode_calibri(s["text"]) if damaged and "Calibri" in s["font"] else s["text"] for s in spans)
        for k, v in _RUPEE.items():
            text = text.replace(k, v)
        text = clean(text)
        if not text.strip():
            # a whitespace-only fragment still separates the words on either side of it
            if frags and text and frags[-1].page == page_no and not frags[-1].text.endswith(" "):
                y = (ln["bbox"][1] + ln["bbox"][3]) / 2
                if abs(frags[-1].yc - y) <= 0.5 * frags[-1].size and ln["bbox"][0] >= frags[-1].x0:
                    frags[-1].text += " "
            continue
        x0, y0, x1, y1 = ln["bbox"]
        spots = seen.setdefault((page_no, text.strip()), [])
        if any(abs(x0 - a) < 2 and abs(y0 - c) < 2 for a, c in spots):
            continue                                                        # fake bold: drawn twice
        spots.append((x0, y0))
        real = [s for s in spans if s["text"].strip()] or spans
        size = max(s["size"] for s in real)
        bold = all((s["flags"] & 16) or "bold" in s["font"].lower() for s in real)
        frags.append(Frag(text, x0, y0, x1, y1, size, bold, page_no, b["number"],
                          y1 <= h * margin, y0 >= h * (1 - margin), ln["dir"][0] < 0.9))
    return frags


# ------------------------------------------------------------------ joining --
_WORD = re.compile(r"[A-Za-z][A-Za-z'’\-]*")


def vocabulary(frags: list[Frag]) -> Counter[str]:
    """Words seen strictly inside fragments (never cut by a fragment edge)."""
    c: Counter[str] = Counter()
    for f in frags:
        toks = f.text.split()
        for t in toks[1:-1]:
            m = _WORD.fullmatch(t.strip(".,;:()[]\"“”‘’"))
            if m:
                c[m.group(0).lower()] += 1
    return c


def _same_line(a: Frag, b: Frag) -> bool:
    return a.page == b.page and abs(a.yc - b.yc) <= 0.45 * max(a.size, b.size) and b.x0 >= a.x0


def _glue_fragment(out: str, t: str, vocab: Counter[str]) -> str:
    """Two fragments of one visual line with no space at the join. The PDF's own spaces
    are in the fragments, so the default is no space; add one only where the text
    plainly needs it."""
    a, b = out[-1], t[0]
    if a in ".,;:)" and b.isalpha() and not out[-2:-1].isdigit():
        return f"{out} {t}"
    wa, wb = re.search(r"[A-Za-z'’]+$", out), re.match(r"[A-Za-z'’]+", t)
    if wa and wb:
        left, right = wa.group(0).lower(), wb.group(0).lower()
        if vocab[left + right] == 0 and vocab[left] > 0 and vocab[right] > 0 and len(left) > 1 and len(right) > 1:
            return f"{out} {t}"
    return out + t


def _wrap(out: str, t: str, vocab: Counter[str]) -> str:
    """Line wrap: words continue on the next line."""
    t = t.lstrip()
    m = re.search(r"([A-Za-z][A-Za-z'’]*)-$", out)
    n = re.match(r"([a-z][A-Za-z'’]*)", t)
    if m and n:
        left, right = m.group(1).lower(), n.group(1).lower()
        if vocab[left + right] > vocab[f"{left}-{right}"]:
            return out[:-1] + t                       # a word hyphenated only by the line break
        return out + t                                # a real compound: "forward-" + "looking"
    if re.search(r"[A-Za-z0-9]-$", out):
        return out + t
    return out + t if out.endswith(" ") else f"{out} {t}"


def join_frags(frags: list[Frag], vocab: Counter[str], tight: bool) -> str:
    """Text of consecutive fragments. ``tight``: fragments on one line are pieces of one
    string (transcripts); otherwise a gap means a separate cell (reports)."""
    out, prev = "", None
    for f in frags:
        if prev is None:
            out = f.text
        elif _same_line(prev, f):
            if out.endswith(" ") or f.text.startswith(" "):
                out += f.text
            elif tight or f.x0 - prev.x1 <= 0.12 * f.size:
                out = _glue_fragment(out, f.text, vocab)
            else:
                out = f"{out} {f.text}"
        else:
            out = _wrap(out.rstrip(), f.text, vocab)
        prev = f
    return re.sub(r"\s+", " ", out).strip()


# ------------------------------------------------------------------- tables --
_NUM = re.compile(
    r"^[(\[]?\s*(?:₹|Rs\.?|US\$|\$|€|£)?\s*[-–−+]?\s*(?:₹|\$)?\d[\d,]*(?:\.\d+)?\s*%?\s*[)\]]?"
    r"(?:\s?(?:bps|x|pp|cr|mn|bn))?[*#^†@]*(?:\(\d\))?$", re.I)
_DASH = {"-", "–", "—", "−", "nil", "n.a.", "na", "n/a"}
_YEARISH = re.compile(r"^(?:FY\s?)?(?:19|20)\d{2}(?:[-–]\d{2})?$", re.I)
_HEADERISH = re.compile(
    r"\b(?:19|20)\d{2}\b|FY\s?\d{2}|Q[1-4]|year ended|quarter|as at|crore|million|lakh|particulars|note|total|"
    r"₹|%|amount|growth|y-o-y|yoy", re.I)
MIN_TABLE_ROWS = 3


def is_number(t: str) -> bool:
    s = t.strip()
    return bool(_NUM.match(s)) and not s.endswith(",")


def is_cell_value(t: str) -> bool:
    s = t.strip()
    return is_number(s) or s.lower() in _DASH


@dataclass
class Table:
    page: int
    columns: list[str]
    rows: list[tuple[str, list[str]]]          # (label, one cell per column)
    stub: str = ""                             # header text above the labels: unit, "Particulars"
    bbox: tuple[float, float, float, float] = (0, 0, 0, 0)
    frag_ids: list[int] = field(default_factory=list)      # indexes into the page's fragment list

    def render_rows(self) -> list[str]:
        out = []
        for label, cells in self.rows:
            vals = " | ".join(c if c else "" for c in cells).strip(" |") if any(cells) else ""
            out.append(f"{label}: {vals}" if label and vals else (label or vals))
        return out

    def header(self) -> str:
        cols = " | ".join(c for c in self.columns if c)
        parts = [p for p in (self.stub, f"Columns: {cols}" if cols else "") if p]
        return "\n".join(parts)


def _explode(f: Frag) -> list[Frag]:
    """Split 'Revenue 8,437 6,900 22%' into label + value cells (x by character share).
    Only when at least two trailing tokens are values and one is clearly a table figure."""
    toks = f.text.split()
    k = 0
    while k < len(toks) and is_cell_value(toks[-1 - k]):
        k += 1
    tail = toks[len(toks) - k:]
    if k < 2 or not any("," in t or "." in t or "%" in t for t in tail if is_number(t)):
        return [f]
    head = " ".join(toks[: len(toks) - k])
    if head and len(head.split()) > 12:
        return [f]
    pieces = ([head] if head else []) + tail
    total = sum(len(p) for p in pieces) + len(pieces) - 1
    out, pos, width = [], 0, f.x1 - f.x0
    for p in pieces:
        a, b = f.x0 + width * pos / total, f.x0 + width * (pos + len(p)) / total
        out.append(Frag(p, a, f.y0, b, f.y1, f.size, f.bold, f.page, f.block, f.top, f.bottom, f.rotated))
        pos += len(p) + 1
    return out


def _rows(cells: list[tuple[int, Frag]]) -> list[list[tuple[int, Frag]]]:
    """Cluster fragments into visual rows by baseline, each row sorted left to right."""
    rows: list[list[tuple[int, Frag]]] = []
    centre = 0.0
    for item in sorted(cells, key=lambda it: (it[1].yc, it[1].x0)):
        f = item[1]
        if rows and abs(f.yc - centre) <= max(2.0, 0.35 * f.size):
            rows[-1].append(item)
        else:
            rows.append([item])
            centre = f.yc
    for r in rows:
        r.sort(key=lambda it: it[1].x0)
    return rows


def _letters(items: list[tuple[int, Frag]]) -> float:
    t = "".join(f.text for _, f in items)
    n = sum(ch.isalpha() for ch in t)
    return n / max(1, n + sum(ch.isdigit() for ch in t))


def _regions(rows: list[list[tuple[int, Frag]]], width: float) -> list[list[list[tuple[int, Frag]]]]:
    """Split two-column pages at the gutter so a table never absorbs the text beside it."""
    best_x, best_n = None, 0
    grid = [width * q / 100 for q in range(32, 69)]
    free: dict[float, list[bool]] = {}
    for x in grid:
        flags = []
        for r in rows:
            crossed = any(f.x0 - 3 < x < f.x1 + 3 for _, f in r)
            both = any(f.x1 <= x for _, f in r) and any(f.x0 >= x for _, f in r)
            flags.append(not crossed and (both or len(r) == 1))
        free[x] = flags
        n = sum(1 for r, ok in zip(rows, flags) if ok and any(f.x1 <= x for _, f in r) and any(f.x0 >= x for _, f in r))
        if n > best_n:
            best_x, best_n = x, n
    if best_x is None or best_n < 6:
        return [rows]
    out: list[list[list[tuple[int, Frag]]]] = []
    run: list[list[tuple[int, Frag]]] = []
    single: list[list[tuple[int, Frag]]] = []

    def flush_run() -> None:
        nonlocal run
        if not run:
            return
        left = [[it for it in r if it[1].x1 <= best_x] for r in run]
        right = [[it for it in r if it[1].x0 >= best_x] for r in run]
        lflat, rflat = [i for r in left for i in r], [i for r in right for i in r]
        two = (sum(1 for a, b in zip(left, right) if a and b) >= 6 and _letters(lflat) >= 0.35 and _letters(rflat) >= 0.35
               and _prose_share(left) >= 0.25 or (_prose_share(left) >= 0.25 and _prose_share(right) >= 0.25))
        if two:
            if single:
                out.append(list(single))
                single.clear()
            out.append([r for r in left if r])
            out.append([r for r in right if r])
        else:
            single.extend(run)
        run = []

    for r, ok in zip(rows, free[best_x]):
        if ok:
            run.append(r)
        else:
            flush_run()
            single.append(r)
    flush_run()
    if single:
        out.append(list(single))
    return out


def _prose_share(rows: list[list[tuple[int, Frag]]]) -> float:
    """Share of rows that look like running text (a fragment of 5+ words)."""
    rows = [r for r in rows if r]
    return sum(any(len(f.text.split()) >= 5 and _letters([it]) > 0.8 for it in r for _, f in [it]) for r in rows) / max(1, len(rows))


def _numeric_row(r: list[tuple[int, Frag]]) -> bool:
    """A data row: a figure (not a year) beside a label, or two or more figures.
    Years alone are column headers ("2026 | 2025"), not data."""
    nums = [i for i, (_, f) in enumerate(r) if is_number(f.text) and not _YEARISH.match(f.text.strip())]
    if nums:
        return nums[-1] > 0 or len(nums) >= 2
    dashes = sum(f.text.strip().lower() in _DASH for _, f in r)
    return dashes >= 2 and any(_letters([it]) > 0.5 and len(it[1].text.strip()) > 3 for it in r)


def find_tables(frags: list[Frag], width: float) -> list[Table]:
    """Structured tables on one page. ``frags`` are the page's non-boilerplate fragments;
    claimed fragments are marked via Table.frag_ids (indexes into ``frags``)."""
    cells: list[tuple[int, Frag]] = []
    for i, f in enumerate(frags):
        if not f.rotated and not f.heading:
            cells.extend((i, p) for p in _explode(f))
    tables: list[Table] = []
    for region in _regions(_rows(cells), width):
        tables.extend(_tables_in(region))
    tables.sort(key=lambda t: (t.bbox[1], t.bbox[0]))
    return tables


def _tables_in(rows: list[list[tuple[int, Frag]]]) -> list[Table]:
    out, i, n = [], 0, len(rows)
    pitch = _median([rows[k + 1][0][1].yc - rows[k][0][1].yc for k in range(n - 1)]) or 12.0
    last_used = -1
    while i < n:
        if not _numeric_row(rows[i]):
            i += 1
            continue
        j, last, miss = i, i, 0
        while j + 1 < n:
            nxt = rows[j + 1]
            if nxt[0][1].yc - rows[j][0][1].yc > max(40.0, 3.5 * pitch):
                break
            if _numeric_row(nxt):
                last, miss = j + 1, 0
            else:
                miss += 1
                words = sum(len(f.text.split()) for _, f in nxt)
                if miss > 3 or words > 16:
                    break
            j += 1
        t = _build(rows, i, last, last_used)
        if t:
            out.append(t)
            last_used = last
        i = last + 1
    return out


def _median(v: list[float]) -> float:
    s = sorted(x for x in v if x > 0)
    return s[len(s) // 2] if s else 0.0


def _build(rows: list[list[tuple[int, Frag]]], start: int, end: int, floor: int) -> Table | None:
    body = rows[start:end + 1]
    numeric = [r for r in body if _numeric_row(r)]
    if len(numeric) < MIN_TABLE_ROWS:
        return None
    # value columns: merge the x-intervals of value cells that are not a row's first text
    spans: list[list[float]] = []
    for r in numeric:
        for k, (_, f) in enumerate(r):
            if is_cell_value(f.text) and (k > 0 or len(r) > 1 and all(is_cell_value(g.text) for _, g in r)):
                spans.append([f.x0, f.x1, 1])
    spans.sort()
    cols: list[list[float]] = []
    for a, b, _ in spans:
        if cols and a <= cols[-1][1] + 1.0:
            cols[-1][1] = max(cols[-1][1], b)
            cols[-1][2] += 1
        else:
            cols.append([a, b, 1])
    # serial-number columns left of the labels are part of the label, stray one-off cells are not columns
    label_x = _median([min((f.x0 for _, f in r if not is_cell_value(f.text)), default=0.0) for r in numeric])
    cols = [c for c in cols if c[2] >= max(2, 0.15 * len(numeric)) and c[0] > label_x]
    if not cols or max(c[2] for c in cols) < MIN_TABLE_ROWS:
        return None
    first = cols[0][0]

    def col_of(f: Frag) -> int | None:
        best, score = None, 0.0
        for ci, (a, b, _) in enumerate(cols):
            ov = min(f.x1, b) - max(f.x0, a)
            if ov > score:
                best, score = ci, ov
        if best is None and f.x0 >= first - 2:
            mid = (f.x0 + f.x1) / 2
            best = min(range(len(cols)), key=lambda c: abs((cols[c][0] + cols[c][1]) / 2 - mid))
        return best

    ids: list[int] = []
    out_rows: list[tuple[str, list[str]]] = []
    for r in body:
        label, vals = [], [""] * len(cols)
        for idx, f in r:
            ids.append(idx)
            c = col_of(f) if f.x1 > first - 1 and (is_cell_value(f.text) or f.x0 >= first - 4) else None
            t = re.sub(r"\s+", " ", f.text).strip()
            if c is None:
                label.append(t)
            else:
                vals[c] = f"{vals[c]} {t}".strip()
        out_rows.append((" ".join(label), vals))
    out_rows = _merge_wrapped(out_rows)
    if sum(1 for lab, v in out_rows if lab and any(v)) < MIN_TABLE_ROWS - 1 and len(cols) < 3:
        return None

    # header rows just above the body; short label-only rows on the way ("Income") belong to the body
    heads = [""] * len(cols)
    stub: list[str] = []
    k, y, taken, leads = start - 1, body[0][0][1].yc, 0, 0
    picked: list[list[tuple[int, Frag]]] = []
    while k > floor and taken < 6:
        r = rows[k]
        text = " ".join(f.text for _, f in r)
        if y - r[0][1].yc > 60 or len(text.split()) > 18:
            break
        over = any(f.x1 > first - 5 for _, f in r)
        if not (over or _HEADERISH.search(text)):
            if picked or leads >= 2 or len(text.split()) > 6:
                break
            leads += 1
            ids.extend(i for i, _ in r)
            out_rows.insert(0, (re.sub(r"\s+", " ", text).strip(), [""] * len(cols)))
        else:
            picked.append(r)
            taken += 1
        y = r[0][1].yc
        k -= 1
    for r in reversed(picked):
        for idx, f in r:
            ids.append(idx)
            t = re.sub(r"\s+", " ", f.text).strip()
            hit = [c for c, (a, b, _) in enumerate(cols) if min(f.x1, b) - max(f.x0, a) > 0]
            if not hit and f.x1 > first - 5:
                mid = (f.x0 + f.x1) / 2
                near = min(range(len(cols)), key=lambda c: abs((cols[c][0] + cols[c][1]) / 2 - mid))
                hit = [near] if abs((cols[near][0] + cols[near][1]) / 2 - mid) < 45 else []
            if hit and not (len(hit) == len(cols) > 1):       # a line spanning every column is a caption
                for c in hit:
                    heads[c] = f"{heads[c]} {t}".strip()
            else:
                stub.append(t)
    every = [f for r in body + picked for _, f in r]
    bbox = (min(f.x0 for f in every), min(f.y0 for f in every), max(f.x1 for f in every), max(f.y1 for f in every))
    return Table(every[0].page, heads, out_rows, " ".join(stub), bbox, sorted(set(ids)))


def _merge_wrapped(rows: list[tuple[str, list[str]]]) -> list[tuple[str, list[str]]]:
    """A label that wraps onto the next line: 'Net profit attributable to' + 'owners: 1 | 2'."""
    out: list[tuple[str, list[str]]] = []
    for label, vals in rows:
        if out and not any(out[-1][1]) and out[-1][0] and label:
            prev = out[-1][0]
            if label[:1].islower() or re.search(r"(?:,|\band|\bof|\bto|\bfor|\bin|\bthe|\bby|\bon|\bfrom|\bor|&|-)$", prev):
                out[-1] = (f"{prev} {label}", vals)
                continue
        out.append((label, vals))
    return out


# -------------------------------------------------------------------- basis --
def page_basis(texts: list[str], window: int = 4) -> list[str | None]:
    """'consolidated' / 'standalone' for pages inside the financial-statement parts.

    Indian annual reports print both sets of statements as two long runs of pages that
    are near-duplicates of each other. Each page votes by which word it uses more; a
    page is labelled only where its neighbourhood clearly agrees.
    """
    votes = []
    for t in texts:
        c, s = t.lower().count("consolidated"), t.lower().count("standalone")
        votes.append(1 if c > s else -1 if s > c else 0)
    out: list[str | None] = []
    for i in range(len(votes)):
        near = votes[max(0, i - window): i + window + 1]
        pos, neg = near.count(1), near.count(-1)
        if max(pos, neg) >= 0.6 * len(near) and min(pos, neg) <= 0.25 * max(pos, neg):
            out.append("consolidated" if pos > neg else "standalone")
        else:
            out.append(None)
    return out
