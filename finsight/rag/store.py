"""Load parsed documents into documents / doc_sections / doc_tables / doc_chunks (idempotent).

- Only companies with ``companies.doc_coverage = true`` may be loaded (CLAUDE.md §4).
- Same file + same sha256 + same chunker version = skipped.
- A changed file (or chunker version) becomes a new ``documents`` row; the old row
  is kept with ``is_current = false`` so audit trails can still resolve it.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import Connection, text

from finsight.config import ROOT
from finsight.rag.chunking import CHUNKER_VERSION, Chunk, ParsedDoc, Section


class NotCovered(ValueError):
    """Raised when asked to index documents for a company without doc_coverage."""


@dataclass
class LoadResult:
    status: str               # 'inserted' | 'unchanged' | 'replaced'
    doc_id: int
    n_chunks: int
    n_tables: int = 0


def _rel(p) -> str:
    try:
        return p.resolve().relative_to(ROOT).as_posix()
    except ValueError:
        return p.as_posix()


def covered_symbols(conn: Connection) -> set[str]:
    return {r[0] for r in conn.execute(text("SELECT symbol FROM companies WHERE doc_coverage"))}


def context_header(company: str, doc: ParsedDoc, section: Section | None, chunk: Chunk, roles: dict[str, str]) -> str:
    """What a page-bounded chunk loses about where it came from; searched, never cited."""
    if doc.doc_type == "annual_report":
        parts = [company, f"FY{doc.fiscal_year} annual report"]
        if chunk.basis:
            parts.append(f"{chunk.basis} financial statements")
        if section and section.heading:
            parts.append(" ".join(section.heading.split()[:20]))
        return " | ".join(parts)
    when = f" ({doc.event_date:%B %Y})" if doc.event_date else ""
    parts = [company, f"Q{doc.fiscal_quarter} FY{doc.fiscal_year} earnings call transcript{when}"]
    if chunk.speakers:
        who = [f"{s} ({roles[s]})" if roles.get(s) in ("management", "analyst") else s for s in chunk.speakers[:4]]
        parts.append(f"speaker: {', '.join(who)}")
    return " | ".join(parts)


def load_document(conn: Connection, doc: ParsedDoc) -> LoadResult:
    co = conn.execute(text("SELECT name, doc_coverage FROM companies WHERE symbol = :s"), {"s": doc.symbol}).one_or_none()
    if not co or not co.doc_coverage:
        raise NotCovered(f"{doc.symbol} has doc_coverage = false (or is unknown); its documents are not indexed")
    path = _rel(doc.path)
    row = conn.execute(text("""
        SELECT doc_id, sha256, chunker_version FROM documents WHERE path = :p AND is_current
    """), {"p": path}).one_or_none()
    if row and row.sha256 == doc.sha256 and row.chunker_version == CHUNKER_VERSION:
        n = conn.execute(text("SELECT count(*) FROM doc_chunks WHERE doc_id = :d"), {"d": row.doc_id}).scalar()
        return LoadResult("unchanged", row.doc_id, n)
    if row:
        conn.execute(text("UPDATE documents SET is_current = false WHERE doc_id = :d"), {"d": row.doc_id})
    doc_id = conn.execute(text("""
        INSERT INTO documents (symbol, doc_type, fiscal_year, fiscal_quarter, path, sha256, n_pages,
                               known_at, known_at_basis, event_date, chunker_version)
        VALUES (:s, :t, :fy, :q, :p, :sha, :n, :k, :kb, :ev, :cv)
        ON CONFLICT (path, sha256, chunker_version) DO UPDATE
            SET is_current = true, known_at = EXCLUDED.known_at, known_at_basis = EXCLUDED.known_at_basis,
                event_date = EXCLUDED.event_date
        RETURNING doc_id
    """), dict(s=doc.symbol, t=doc.doc_type, fy=doc.fiscal_year, q=doc.fiscal_quarter, p=path, sha=doc.sha256,
               n=doc.n_pages, k=doc.known_at, kb=doc.known_at_basis, ev=doc.event_date, cv=CHUNKER_VERSION)).scalar()
    # A re-activated old version may still have its rows; rebuild them for consistency.
    for t in ("doc_chunks", "doc_tables", "doc_sections"):
        conn.execute(text(f"DELETE FROM {t} WHERE doc_id = :d"), {"d": doc_id})

    sec_ids: dict[int, int] = {}
    roles: dict[str, str] = {}
    for s in doc.sections:
        sec_ids[s.ord] = conn.execute(text("""
            INSERT INTO doc_sections (doc_id, ord, kind, heading, role, page_start, page_end)
            VALUES (:d, :o, :k, :h, :r, :ps, :pe) RETURNING section_id
        """), dict(d=doc_id, o=s.ord, k=s.kind, h=s.heading, r=s.role, ps=s.page_start, pe=s.page_end)).scalar()
        if s.role and s.heading:
            roles[s.heading] = s.role

    sec_of_table = {c.table_ord: c.section_ord for c in doc.chunks if c.table_ord is not None}
    basis_of_table = {c.table_ord: c.basis for c in doc.chunks if c.table_ord is not None}
    table_ids: dict[int, int] = {}
    for i, t in enumerate(doc.tables):
        table_ids[i] = conn.execute(text("""
            INSERT INTO doc_tables (doc_id, ord, page, section_id, basis, stub, columns, n_rows, bbox)
            VALUES (:d, :o, :p, :sid, :b, :st, :c, :n, :bb) RETURNING table_id
        """), dict(d=doc_id, o=i, p=t.page, sid=sec_ids.get(sec_of_table.get(i)), b=basis_of_table.get(i), st=t.stub,
                   c=t.columns, n=len(t.rows), bb=list(t.bbox))).scalar()
        if t.rows:
            conn.execute(text("INSERT INTO doc_table_rows (table_id, ord, label, cells) VALUES (:t, :o, :l, :c)"),
                         [dict(t=table_ids[i], o=j, l=lab, c=cells) for j, (lab, cells) in enumerate(t.rows)])

    if doc.chunks:
        by_ord = {s.ord: s for s in doc.sections}
        conn.execute(text("""
            INSERT INTO doc_chunks (doc_id, section_id, ord, page, chunk_type, speakers, roles, text, context, n_words,
                                    n_tokens, basis, table_id, injection_suspect)
            VALUES (:d, :sid, :o, :pg, :ct, :sp, :ro, :tx, :cx, :nw, :nt, :ba, :tid, :inj)
        """), [dict(d=doc_id, sid=sec_ids.get(c.section_ord), o=c.ord, pg=c.page, ct=c.chunk_type,
                    sp=c.speakers or None, ro=[roles.get(s, "management") for s in c.speakers] or None, tx=c.text,
                    cx=context_header(co.name, doc, by_ord.get(c.section_ord), c, roles), nw=c.n_words, nt=c.n_tokens,
                    ba=c.basis, tid=table_ids.get(c.table_ord), inj=c.injection_suspect) for c in doc.chunks])
    return LoadResult("replaced" if row else "inserted", doc_id, len(doc.chunks), len(doc.tables))


def refresh_bm25(conn: Connection) -> int:
    """Rebuild term frequencies and corpus statistics from the current index."""
    for t in ("doc_chunk_terms", "bm25_terms", "bm25_chunks", "bm25_corpus"):
        conn.execute(text(f"TRUNCATE {t}"))
    conn.execute(text("""
        INSERT INTO doc_chunk_terms (lexeme, chunk_id, tf)
        SELECT u.lexeme, r.chunk_id, coalesce(array_length(u.positions, 1), 1)
        FROM rag_chunks r, unnest(r.tsv) u
    """))
    conn.execute(text("INSERT INTO bm25_terms SELECT lexeme, count(*) FROM doc_chunk_terms GROUP BY lexeme"))
    conn.execute(text("INSERT INTO bm25_chunks SELECT chunk_id, sum(tf) FROM doc_chunk_terms GROUP BY chunk_id"))
    conn.execute(text("INSERT INTO bm25_corpus (n, avg_len) SELECT count(*), coalesce(avg(len), 1) FROM bm25_chunks"))
    return conn.execute(text("SELECT n FROM bm25_corpus")).scalar() or 0
