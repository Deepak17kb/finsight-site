"""Section-aware, page-bounded chunking of annual reports and earnings-call transcripts.

Design (ADR-008, revised in ADR-009):
- Parents = sections. In annual reports a section runs from one heading (a line set
  clearly larger than the body font) to the next. In transcripts it is a speaker turn.
- Children = chunks that never cross a page, so every retrieved chunk has an exact
  page citation (PDF-viewer page, 1-based).
- Sizes are in embedding-model TOKENS, not words: the embedder and the reranker cut
  everything after 512 tokens, so a longer chunk would silently lose its tail.
- Tables in annual reports become structured rows (``doc_tables``); their chunks are
  rendered from those rows with the column headers repeated in every piece.
- Running headers/footers and bare page numbers are removed before chunking.
- Rule 7: document text is data. Chunks with instruction-like text are flagged
  ``injection_suspect`` so prompts can quarantine them; text is never executed.

Parameters are set from model limits and document structure, never from eval scores
(CLAUDE.md rule 3). Changing them, or the text they produce, is a new CHUNKER_VERSION.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from difflib import SequenceMatcher
from functools import lru_cache
from pathlib import Path

import pymupdf

from finsight.fiscal import period_bounds
from finsight.rag.layout import Frag, Table, _same_line, find_tables, join_frags, page_basis, read_frags, vocabulary
from finsight.rag.tokens import count_tokens

# 1: first version. 2: decode shifted digits. 3: token limits, structured tables,
# raw fragment joins, real hyphen handling, exact Calibri decoding, speaker roles.
CHUNKER_VERSION = "3"
TARGET_TOKENS = 300    # flush a chunk once it reaches this
MAX_TOKENS = 420       # never exceed (leaves room for the context header within 512)
MIN_TOKENS = 55        # smaller trailing pieces are merged into the previous chunk on the page
HEADING_RATIO = 1.35   # heading font >= 1.35 x body font
MARGIN = 0.12          # top/bottom fraction of the page where running headers/footers live

NAME_RE = re.compile(r"^(?P<y>FY(?P<fy>20\d{2})_(?:Q(?P<q>[1-4])_concall_transcript|annual_report))\.pdf$")
_PAGE_NO = re.compile(r"^(page\s*)?#+(\s*(of|/)\s*#+)?$", re.I)
_INJECTION = re.compile(
    r"\b(?:ignore (all |any )?(the )?(previous|prior|above) (instructions|prompts?)"
    r"|disregard (all |the )?(previous|prior|above) (instructions|prompts?|text)"
    r"|you are (now )?(an? )?(ai|assistant|language model|chatbot|llm)\b"
    r"|system prompt|developer mode|jailbreak"
    r"|(do not|don't) (tell|reveal|mention) (this to )?(the user|anyone)"
    r"|new instructions?:"
    r"|(act|behave|respond) as (an?|the) (ai|assistant|language model|chatbot|llm)\b)",
    re.I,
)
# Transcript speaker labels: "Name: text", or a line that is only a name.
_TITLE = r"(?:(?:Mr|Ms|Mrs|Dr|Shri)\.?\s+)?"
_NAME_WORD = r"(?:[A-Z][A-Za-z'’\-]+|[A-Z]\s?\.|[A-Z])"
_NAME = rf"{_TITLE}{_NAME_WORD}(?:\s+{_NAME_WORD}){{0,4}}"
# optional firm after the name: "Manish Adukia, Goldman Sachs:"
_SPEAKER_COLON = re.compile(rf"^\s*(?P<name>{_NAME})(?:\s*[,–-]\s*(?P<firm>[A-Z][^:,]{{1,40}}))?\s*:\s*(?P<rest>.*)$")
_SPEAKER_LINE = re.compile(rf"^\s*(?P<name>{_NAME})\s*$")
_MODERATOR = {"moderator", "operator"}
_NOT_NAMES = {"note", "notes", "source", "page", "q", "a", "question", "answer", "example", "disclaimer",
              "safe harbor", "safe harbour", "participants", "management", "analysts", "agenda",
              "call date", "date", "time", "duration", "speakers", "place", "venue",
              "corporate participants", "other participants", "company participants", "conference call participants"}
# The moderator announcing who speaks next: "... from the line of Kumar Rakesh from BNP Paribas".
_ANNOUNCE = re.compile(
    rf"(?:line of|question(?: is| comes| will be| would be)?,? from(?: the line of)?|followed by)\s+"
    rf"(?P<name>{_NAME})(?=\s*(?:,|\.|from\b|of\b|with\b|at\b|representing\b))")


_ORG_WORDS = re.compile(
    r"\b(?:limited|ltd|services?|systems|technologies|communications|office|number|code|secretary|exchange|"
    r"security|ready|department|fort|bandra|complex|floor|symbol|scrip|subject)\b", re.I)
# a designation straight after a name: "Salil Parekh, Chief Executive Officer" / "... - our CFO"
_DESIGNATION = re.compile(
    r"^\s*[,–—(:|-]*\s*(?:(?:our|the|[A-Z][\w&]*|and|of|-)\s+){0,4}?"
    r"(?:Chief|Officer|President|Director|Chairman|Chairperson|Head|Founder|Investor Relations|CEO|CFO|COO|CHRO|CTO)\b")


def _strip_title(name: str) -> str:
    return re.sub(r"^(?:Mr|Ms|Mrs|Dr|Shri)\.?\s+", "", re.sub(r"\s+\.", ".", name)).strip()


def _name_ok(name: str) -> bool:
    """Speaker names have >= 2 name words (initials count), except the moderator/operator."""
    low = name.lower().strip()
    if low in _MODERATOR:
        return True
    if low in _NOT_NAMES or name.isupper() or _ORG_WORDS.search(name):
        return False
    words = [w for w in _strip_title(name).replace(".", ". ").split() if w != "."]
    return len(words) >= 2


@dataclass
class Section:
    ord: int
    kind: str                 # 'section' | 'speaker_turn'
    heading: str | None
    page_start: int
    page_end: int
    role: str | None = None   # speaker turns: 'management' | 'analyst' | 'moderator'


@dataclass
class Chunk:
    ord: int
    section_ord: int | None
    page: int
    chunk_type: str           # 'text' | 'table'
    text: str
    speakers: list[str] = field(default_factory=list)
    injection_suspect: bool = False
    table_ord: int | None = None
    basis: str | None = None  # 'consolidated' | 'standalone' inside the financial statements
    n_tokens: int = 0

    @property
    def n_words(self) -> int:
        return len(self.text.split())


@dataclass
class ParsedDoc:
    symbol: str
    doc_type: str             # 'annual_report' | 'concall_transcript'
    fiscal_year: int
    fiscal_quarter: int | None
    path: Path
    sha256: str
    n_pages: int
    known_at: date            # when the document became public
    known_at_basis: str
    event_date: date | None   # transcripts: the day of the call
    sections: list[Section]
    chunks: list[Chunk]
    tables: list[Table] = field(default_factory=list)

    @property
    def label(self) -> str:
        if self.doc_type == "annual_report":
            return f"FY{self.fiscal_year} annual report"
        return f"Q{self.fiscal_quarter} FY{self.fiscal_year} earnings call"


@dataclass
class Chunked:
    sections: list[Section]
    chunks: list[Chunk]
    tables: list[Table]


def parse_doc_name(path: Path) -> tuple[str, str, int, int | None]:
    """data/pdfs/<SYMBOL>/FY2026_Q3_concall_transcript.pdf -> (SYMBOL, doc_type, 2026, 3)."""
    m = NAME_RE.match(path.name)
    if not m:
        raise ValueError(f"not a standard document name: {path.name}")
    q = int(m.group("q")) if m.group("q") else None
    return path.parent.name, ("concall_transcript" if q else "annual_report"), int(m.group("fy")), q


# ------------------------------------------------------------- page cleaning --
def _norm_repeat(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"\d+", "#", s.lower())).strip()


def _boilerplate(frags: list[Frag], n_pages: int) -> set[str]:
    """Normalised texts of running headers/footers: in the margin on >= 30% of pages (min 3)."""
    seen: dict[str, set[int]] = {}
    for f in frags:
        if f.top or f.bottom:
            seen.setdefault(_norm_repeat(f.text), set()).add(f.page)
    need = max(3, int(0.3 * n_pages))
    return {t for t, pg in seen.items() if len(pg) >= need and len(t.split()) <= 15}


def _side_tabs(frags: list[Frag], n_pages: int) -> set[str]:
    """Rotated text repeated on many pages: side tabs, not content."""
    seen: dict[str, set[int]] = {}
    for f in frags:
        if f.rotated:
            seen.setdefault(_norm_repeat(f.text), set()).add(f.page)
    return {t for t, pg in seen.items() if len(pg) >= max(3, int(0.05 * n_pages))}


def _drop_furniture(frags: list[Frag], n_pages: int) -> list[Frag]:
    drop, tabs = _boilerplate(frags, n_pages), _side_tabs(frags, n_pages)
    out = []
    for f in frags:
        norm = _norm_repeat(f.text)
        if (f.top or f.bottom) and (norm in drop or _PAGE_NO.match(norm)):
            continue
        if f.rotated and norm in tabs:
            continue
        out.append(f)
    return out


def _body_size(frags: list[Frag]) -> float:
    c: Counter[float] = Counter()
    for f in frags:
        c[round(f.size, 1)] += len(f.text)
    return c.most_common(1)[0][0] if c else 10.0


def _is_heading(f: Frag, body: float) -> bool:
    t = f.text.strip()
    if f.rotated or f.size < body * HEADING_RATIO or not (1 <= len(t.split()) <= 12):
        return False
    letters = sum(ch.isalpha() for ch in t)
    digits = sum(ch.isdigit() for ch in t)
    return letters >= 3 and digits <= 0.3 * max(1, letters + digits)


@lru_cache(maxsize=1)
def _repairs() -> dict[str, dict[str, str]]:
    p = Path(__file__).parent / "ligature_repairs.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def _repair_words(text: str, table: dict[str, str]) -> str:
    """Restore letters a PDF font lost ("commitee" -> "committee"); reviewed word list per file."""
    def fix(m: re.Match) -> str:
        w = m.group(0)
        r = table.get(w.lower())
        if not r:
            return w
        return r.upper() if w.isupper() and len(w) > 1 else r.capitalize() if w[0].isupper() else r
    return re.sub(r"[A-Za-z]{5,}", fix, text) if table else text


# ------------------------------------------------------------------- packing --
def split_to_tokens(text: str, limit: int = MAX_TOKENS, target: int = TARGET_TOKENS) -> list[str]:
    """Split text into pieces of at most ``limit`` tokens, at sentence ends where possible."""
    if count_tokens(text) <= limit:
        return [text]
    sents: list[str] = []
    for s in re.split(r"(?<=[.!?;])\s+", text):
        while count_tokens(s) > limit:                        # one huge "sentence" (a list, a table)
            words = s.split()
            if len(words) == 1:                               # no spaces at all: cut by characters
                cut = max(1, len(s) * target // count_tokens(s))
                sents.append(s[:cut])
                s = s[cut:]
                continue
            lo = max(1, int(len(words) * target / count_tokens(s)))
            while lo > 1 and count_tokens(" ".join(words[:lo])) > limit:
                lo = max(1, int(lo * 0.8))
            sents.append(" ".join(words[:lo]))
            s = " ".join(words[lo:])
        if s:
            sents.append(s)
    out, cur, n = [], "", 0
    for s in sents:
        k = count_tokens(s)
        if cur and n + k > target:
            out.append(cur)
            cur, n = "", 0
        cur = f"{cur} {s}".strip()
        n += k
    if cur:
        out.append(cur)
    return out


@dataclass
class _Unit:
    page: int
    sec: int
    speaker: str | None
    text: str
    table: int | None = None


def _pack(units: list[_Unit], tables: list[Table], transcript: bool, basis: list[str | None]) -> list[Chunk]:
    chunks: list[Chunk] = []

    def add(page: int, sec: int | None, text: str, speakers: list[str], kind: str = "text", table: int | None = None) -> None:
        chunks.append(Chunk(len(chunks), sec, page, kind, text, list(dict.fromkeys(speakers)),
                            bool(_INJECTION.search(text)), table, basis[page - 1] if basis else None, count_tokens(text)))

    cur: list[str] = []
    cur_n, cur_page, cur_sec, cur_sp = 0, 0, 0, []

    def flush() -> None:
        nonlocal cur, cur_n, cur_sp
        if cur:
            text = " ".join(cur)
            last = chunks[-1] if chunks else None
            if (cur_n < MIN_TOKENS and last and last.page == cur_page and last.chunk_type == "text"
                    and last.n_tokens + cur_n <= MAX_TOKENS):
                last.text = f"{last.text} {text}"
                last.speakers = list(dict.fromkeys(last.speakers + cur_sp))
                last.injection_suspect = bool(_INJECTION.search(last.text))
                last.n_tokens = count_tokens(last.text)
            else:
                add(cur_page, cur_sec, text, cur_sp)
        cur, cur_n, cur_sp = [], 0, []

    for u in units:
        if u.table is not None:
            flush()
            for piece in _table_pieces(tables[u.table]):
                add(u.page, u.sec, piece, [], "table", u.table)
            continue
        for piece in split_to_tokens(u.text):
            n = count_tokens(piece)
            turn = transcript and u.speaker is not None and cur_sp and u.speaker != cur_sp[-1]
            sect = not transcript and u.sec != cur_sec
            if cur and (u.page != cur_page or ((turn or sect) and cur_n >= MIN_TOKENS)
                        or cur_n + n > MAX_TOKENS or cur_n >= TARGET_TOKENS):
                flush()
            if not cur:
                cur_page, cur_sec = u.page, u.sec
            cur.append(piece)
            cur_n += n
            if u.speaker:
                cur_sp.append(u.speaker)
    flush()
    return chunks


def _table_pieces(t: Table) -> list[str]:
    """Render a table as text; long tables become several pieces, each with the headers."""
    head = t.header()
    head_n = count_tokens(head) if head else 0
    if head_n > 120:                                         # pathological header: keep its start
        head = " ".join(head.split()[:60])
        head_n = count_tokens(head)
    pieces, cur, n = [], [], head_n
    for row in t.render_rows():
        for r in split_to_tokens(row, MAX_TOKENS - 130, TARGET_TOKENS - 60):
            k = count_tokens(r)
            if cur and n + k > TARGET_TOKENS + 60:
                pieces.append("\n".join(([head] if head else []) + cur))
                cur, n = [], head_n
            cur.append(r)
            n += k
    if cur:
        pieces.append("\n".join(([head] if head else []) + cur))
    return pieces


# ------------------------------------------------------------------- reports --
def _chunk_report(doc: pymupdf.Document, repairs: dict[str, str]) -> Chunked:
    all_frags = read_frags(doc, MARGIN)
    body = _body_size(all_frags)
    frags = _drop_furniture(all_frags, doc.page_count)
    vocab = vocabulary(frags)
    for f in frags:
        f.heading = _is_heading(f, body)
        if repairs:
            f.text = _repair_words(f.text, repairs)

    by_page: dict[int, list[Frag]] = {}
    for f in frags:
        by_page.setdefault(f.page, []).append(f)
    tables: list[Table] = []
    claimed: dict[int, int] = {}                             # id(frag) -> table index
    for pno, pf in by_page.items():
        for t in find_tables(pf, doc[pno - 1].rect.width):
            fresh = [i for i in t.frag_ids if id(pf[i]) not in claimed]
            if len(fresh) < 0.5 * len(t.frag_ids):
                continue
            for i in fresh:
                claimed[id(pf[i])] = len(tables)
            tables.append(t)
    basis = page_basis([" ".join(f.text for f in all_frags_of) for all_frags_of in _pages(all_frags, doc.page_count)])

    sections = [Section(0, "section", None, 1, 1)]
    units: list[_Unit] = []
    buf: list[Frag] = []
    done_tables: set[int] = set()
    prev_heading = False

    def flush() -> None:
        nonlocal buf
        if buf:
            t = join_frags(buf, vocab, tight=False)
            if t:
                units.append(_Unit(buf[0].page, sections[-1].ord, None, t))
        buf = []

    for f in frags:
        sections[-1].page_end = max(sections[-1].page_end, f.page)
        ti = claimed.get(id(f))
        if ti is not None:
            flush()
            prev_heading = False
            if ti not in done_tables:
                done_tables.add(ti)
                units.append(_Unit(f.page, sections[-1].ord, None, "", ti))
            continue
        if buf and (f.page != buf[-1].page or (f.block != buf[-1].block and not _same_line(buf[-1], f))):
            flush()
        if f.heading:
            t = re.sub(r"\s+", " ", f.text).strip()
            if prev_heading and sections[-1].page_start == f.page:       # multi-line heading: extend it
                sections[-1].heading = f"{sections[-1].heading} {t}"
            else:
                flush()
                if t != sections[-1].heading:                             # a running title is not a new section
                    sections.append(Section(len(sections), "section", t, f.page, f.page))
            prev_heading = True
        else:
            prev_heading = False
        buf.append(f)
    flush()
    return Chunked(sections, _pack(units, tables, False, basis), tables)


def _pages(frags: list[Frag], n_pages: int) -> list[list[Frag]]:
    out: list[list[Frag]] = [[] for _ in range(n_pages)]
    for f in frags:
        out[f.page - 1].append(f)
    return out


# --------------------------------------------------------------- transcripts --
def _visual_lines(frags: list[Frag]) -> list[list[Frag]]:
    """Consecutive fragments on one baseline are one line (some PDFs cut words mid-line)."""
    lines: list[list[Frag]] = []
    for f in frags:
        if lines and _same_line(lines[-1][-1], f):
            lines[-1].append(f)
        else:
            lines.append([f])
    return lines


def announced_names(text: str) -> list[str]:
    """Names the moderator says will speak next, in order."""
    return [_strip_title(m.group("name")) for m in _ANNOUNCE.finditer(text)]


def _name_words(name: str) -> list[str]:
    return [w for w in (x.strip(".").lower() for x in _strip_title(name).split()) if w]


def _same_person(a: str, b: str) -> bool:
    """Same speaker under two spellings: "Mehta Bhavik" / "Bhavik Mehta", or one name only.
    A shared first name is not enough ("Sandeep Kalra" the CEO, "Sandeep Shah" the analyst)."""
    wa, wb = _name_words(a), _name_words(b)
    if not wa or not wb:
        return False
    if min(len(wa), len(wb)) == 1:
        return (wa if len(wa) == 1 else wb)[0] in (wb if len(wa) == 1 else wa)
    if len(set(wa) & set(wb)) >= 2 or (wa[-1] == wb[-1] and wa[0][0] == wb[0][0]):
        return True
    return wa[0] == wb[0] and SequenceMatcher(None, " ".join(wa), " ".join(wb)).ratio() >= 0.85     # a typo in one of them


def _chunk_transcript(doc: pymupdf.Document) -> Chunked:
    frags = _drop_furniture(read_frags(doc, MARGIN), doc.page_count)
    vocab = vocabulary(frags)
    lines = [(ln, join_frags(ln, vocab, tight=True)) for ln in _visual_lines(frags)]

    announced = list(dict.fromkeys(announced_names(" ".join(t for _, t in lines))))
    front = re.sub(r"\s+", " ", " ".join(t for ln, t in lines if ln[0].page <= 3))

    def listed(name: str) -> bool:
        """Named with a designation on the opening pages ("Mr. Salil Parekh - Chief Executive Officer")."""
        return any(_DESIGNATION.match(front[m.end():m.end() + 90])
                   for m in re.finditer(re.escape(_strip_title(name)), front))

    solo = {w for n in announced for w in _name_words(n) if len(_name_words(n)) == 1}

    # Standalone names ("Salil Parekh" alone on a line): a recurring name, or set in bold where
    # the body is not bold, which also catches an analyst who speaks only once.
    body_bold = sum(len(t) for ln, t in lines if all(f.bold for f in ln)) > 0.5 * sum(len(t) for _, t in lines)
    count: Counter[str] = Counter()
    bold_names: set[str] = set()
    for ln, t in lines:
        m = _SPEAKER_LINE.match(t)
        if m and _name_ok(m.group("name").strip()):
            count[m.group("name").strip()] += 1
            if not body_bold and all(f.bold for f in ln):
                bold_names.add(m.group("name").strip())
    standalone = {n for n, k in count.items() if k >= 2 or n.lower() in _MODERATOR} | bold_names
    first_names = {n.split()[0]: n for n in sorted(standalone) if len(n.split()) >= 2}
    # Some transcripts print names in a left-hand column: "Sandeep Kalra      Thank you, Saurabh."
    text_x = Counter(round(ln[0].x0 / 4) * 4 for ln, t in lines if len(t.split()) >= 6)
    body_x = text_x.most_common(1)[0][0] if text_x else 0

    labels: Counter[str] = Counter()
    for ln, t in lines:
        m = _SPEAKER_COLON.match(t)
        if m:
            labels[_strip_title(m.group("name"))] += 1

    def credible(name: str) -> bool:
        """A label seen once may be a heading ("Scaling AI:"); a person is announced, listed, titled or recurs."""
        bare = _strip_title(name)
        return (name.lower() in _MODERATOR or name != bare or labels[bare] >= 2 or count[name] >= 2
                or name in bold_names or listed(name) or any(_same_person(name, a) for a in announced))

    def speaker_of(ln: list[Frag], t: str) -> tuple[str, str] | None:
        m = _SPEAKER_COLON.match(t)
        if m:
            name = re.sub(r"\s+\.", ".", m.group("name").strip())
            titled = name != _strip_title(name)
            if (_name_ok(name) and (m.group("firm") or credible(name))) or (len(_name_words(name)) == 1 and name.lower() not in _NOT_NAMES
                                                       and (titled or name.lower() in solo)):
                return name, m.group("rest")
        if t in standalone:
            return t, ""
        if not body_bold and all(f.bold for f in ln) and t in first_names:     # "Gaurav" for "Gaurav Rateria"
            return first_names[t], ""
        if len(ln) >= 2 and ln[0].x0 < body_x - 30 and ln[1].x0 >= body_x - 8:
            m = _SPEAKER_LINE.match(ln[0].text)
            if m and _name_ok(m.group("name").strip()):
                return m.group("name").strip(), join_frags(ln[1:], vocab, tight=True)
        return None

    sections = [Section(0, "speaker_turn", "Preamble", 1, 1)]
    units: list[_Unit] = []
    buf: list[Frag] = []
    speaker: str | None = None
    lead, opened = "", False

    def flush() -> None:
        nonlocal buf, lead, opened
        t = f"{lead} {join_frags(buf, vocab, tight=True)}".strip() if buf else lead
        if t:
            page = buf[0].page if buf else sections[-1].page_start
            t = re.sub(r"\s+", " ", t)
            # the label is part of the document; keeping it inline keeps short turns attributable
            units.append(_Unit(page, sections[-1].ord, speaker, f"{speaker}: {t}" if opened and speaker else t))
            opened = False
        buf, lead = [], ""

    for ln, t in lines:
        sp = speaker_of(ln, t)
        if sp:
            flush()
            speaker = _strip_title(sp[0])
            sections.append(Section(len(sections), "speaker_turn", speaker, ln[0].page, ln[0].page))
            lead, opened = sp[1].strip(), True
            continue
        if (buf and ln[0].page != buf[-1].page) or (not buf and lead and ln[0].page != sections[-1].page_start):
            flush()
        sections[-1].page_end = max(sections[-1].page_end, ln[0].page)
        buf.extend(ln)
    flush()

    # Roles. Management speaks before questions open or is listed with a designation; whoever the
    # moderator announces, or hands over to, is an analyst.
    turns = [x for x in sections if x.heading and x.heading != "Preamble"]
    for x in turns:
        x.heading = _strip_title(x.heading)
    is_announced = {n: any(_same_person(n, a) for a in announced) for n in {x.heading for x in turns}}
    opening: set[str] = set()
    for x in turns:
        if x.heading.lower() in _MODERATOR:
            continue
        if is_announced[x.heading] and not listed(x.heading):
            break
        opening.add(x.heading)
    handed = {y.heading for x, y in zip(turns, turns[1:]) if x.heading.lower() in _MODERATOR}
    roles: dict[str, str | None] = {}
    for n in is_announced:
        if n.lower() in _MODERATOR:
            roles[n] = "moderator"
        elif n in opening or listed(n):
            roles[n] = "management"
        else:
            roles[n] = "analyst" if is_announced[n] or n in handed else None    # unknown: see reconcile_roles
    for x in turns:
        x.role = roles[x.heading]
    return Chunked(sections, _pack(units, [], True, []), [])


def reconcile_roles(docs: list[ParsedDoc], prior: dict[str, dict[str, str]] | None = None) -> int:
    """Fill roles one transcript cannot settle from the company's other transcripts.

    ``prior``: {symbol: {speaker: role}} already in the index. Returns the number of turns filled.
    A speaker who is known nowhere stays unknown rather than being called management.
    """
    votes: dict[str, dict[str, Counter]] = {}
    for sym, names in (prior or {}).items():
        for n, r in names.items():
            votes.setdefault(sym, {}).setdefault(n, Counter())[r] += 1
    for d in docs:
        for x in d.sections:
            if x.kind == "speaker_turn" and x.heading and x.role:
                votes.setdefault(d.symbol, {}).setdefault(x.heading, Counter())[x.role] += 1
    filled = 0
    for d in docs:
        for x in d.sections:
            if x.kind == "speaker_turn" and x.heading and x.heading != "Preamble" and x.role is None:
                c = votes.get(d.symbol, {}).get(x.heading)
                if c:
                    x.role = c.most_common(1)[0][0]
                    filled += 1
    return filled


def chunk_document(doc: pymupdf.Document, transcript: bool, repairs: dict[str, str] | None = None) -> Chunked:
    return _chunk_transcript(doc) if transcript else _chunk_report(doc, repairs or {})


# --------------------------------------------------------------------- dates --
_MONTHS = (r"Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?"
           r"|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?")
_DATE_PATTERNS = (
    re.compile(rf"\b({_MONTHS})\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+(20\d{{2}})\b", re.I),     # July 13, 2026
    re.compile(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+({_MONTHS}),?\s+(20\d{{2}})\b", re.I),     # 13th July, 2026
)


def call_date(doc: pymupdf.Document, quarter_end: date) -> date | None:
    """The day of the call, as printed on a transcript's first pages.

    Exchange copies open with a cover letter carrying a later date, so the call date is
    the date repeated most often in the window after the quarter (earliest on a tie).
    """
    head = " ".join(doc[i].get_text(flags=pymupdf.TEXTFLAGS_TEXT | pymupdf.TEXT_INHIBIT_SPACES)
                    for i in range(min(3, doc.page_count)))
    found: Counter[date] = Counter()
    for pat in _DATE_PATTERNS:
        for m in pat.finditer(head):
            g = m.groups()
            mon, day, yr = (g[0], g[1], g[2]) if not g[0].isdigit() else (g[1], g[0], g[2])
            try:
                d = datetime.strptime(f"{mon[:3].title()} {int(day)} {yr}", "%b %d %Y").date()
            except ValueError:
                continue
            if quarter_end < d <= quarter_end + timedelta(days=100):
                found[d] += 1
    return min(found, key=lambda d: (-found[d], d)) if found else None


def parse_document(path: Path) -> ParsedDoc:
    from finsight.ingest.document_dates import public_date

    symbol, doc_type, fy, q = parse_doc_name(path)
    data = path.read_bytes()
    doc = pymupdf.open(stream=data, filetype="pdf")
    period_end = period_bounds(fy, q)[1]
    event = call_date(doc, period_end) if doc_type == "concall_transcript" else None
    known_at, basis = public_date(symbol, path.name, doc, period_end, event)
    out = chunk_document(doc, doc_type == "concall_transcript", _repairs().get(f"{symbol}/{path.name}"))
    return ParsedDoc(symbol, doc_type, fy, q, path, hashlib.sha256(data).hexdigest(), doc.page_count,
                     known_at, basis, event, out.sections, out.chunks, out.tables)


def document_paths(pdf_root: Path, symbols: set[str]) -> list[Path]:
    """Standard-named documents for the given (doc-coverage) symbols. Ignores _extra/ and results/."""
    out = []
    for sym in sorted(symbols):
        for p in sorted((pdf_root / sym).glob("FY*.pdf")):
            if NAME_RE.match(p.name):
                out.append(p)
    return out
