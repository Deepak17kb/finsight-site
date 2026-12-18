"""Retrieval over the document index: dense, BM25 and hybrid (RRF).

Coverage rule (CLAUDE.md §4), enforced here from ``companies.doc_coverage`` and
never from an LLM's judgement: a company without documents gets an explicit
``no_documents`` reason. It never gets the nearest chunk from another company.

Point in time: ``as_of`` keeps only documents public on that date (``known_at``).
"""

from __future__ import annotations

from datetime import date
from typing import Callable, Literal

from pydantic import BaseModel
from sqlalchemy import Connection, text

from finsight.config import DEMO, DEMO_NOTE
from finsight.rag.embed import EMBED_MODEL, embed_query, to_pgvector

Method = Literal["dense", "bm25", "hybrid"]
RRF_K = 60          # standard RRF constant (Cormack et al. 2009); not tuned
BM25_K1, BM25_B = 1.2, 0.75     # the usual defaults; not tuned
CANDIDATES = 50     # per-retriever candidate depth before fusion


class Hit(BaseModel):
    chunk_id: int
    doc_id: int
    symbol: str
    doc_type: str
    fiscal_year: int
    fiscal_quarter: int | None
    path: str
    page: int
    chunk_type: str
    basis: str | None
    section: str | None
    speakers: list[str] | None
    roles: list[str] | None
    context: str
    text: str
    score: float
    doc_sha256: str
    injection_suspect: bool

    @property
    def citation(self) -> str:
        return f"{self.path}#page={self.page}"


class NoDocuments(BaseModel):
    symbol: str
    reason: str


class RetrievalResult(BaseModel):
    status: Literal["ok", "no_documents"]
    method: str
    hits: list[Hit] = []
    not_covered: list[NoDocuments] = []


def no_documents_reason(name: str) -> str:
    if DEMO:
        return (f"This hosted demo of FinSight has financial and governance data for {name} but no annual reports or "
                f"call transcripts ({DEMO_NOTE}), so it cannot answer document or management-commentary questions "
                "about it.")
    return (f"FinSight has financial and governance data for {name} but no annual reports or call "
            "transcripts, so it cannot answer document or management-commentary questions about it.")


_FIELDS = """r.chunk_id, r.doc_id, r.symbol, r.doc_type, r.fiscal_year, r.fiscal_quarter, r.path, r.page, r.chunk_type,
             r.basis, r.section_heading AS section, r.speakers, r.roles, r.context, r.text, r.doc_sha256,
             r.injection_suspect"""


def _filters(symbols: list[str], as_of: date | None, doc_types: list[str] | None) -> tuple[str, dict]:
    where, params = ["r.symbol = ANY(:syms)"], {"syms": symbols}
    if as_of:
        where.append("r.known_at <= :as_of")
        params["as_of"] = as_of
    if doc_types:
        where.append("r.doc_type = ANY(:dts)")
        params["dts"] = doc_types
    return " AND ".join(where), params


def _dense(conn: Connection, qvec, where: str, params: dict, k: int) -> list[dict]:
    conn.execute(text("SET LOCAL hnsw.iterative_scan = strict_order"))
    conn.execute(text("SET LOCAL hnsw.ef_search = 200"))
    rows = conn.execute(text(f"""
        SELECT {_FIELDS}, 1 - (r.embedding <=> CAST(:q AS vector)) AS score
        FROM rag_chunks r WHERE {where} AND r.embedding IS NOT NULL
        ORDER BY r.embedding <=> CAST(:q AS vector) LIMIT :k
    """), params | {"q": to_pgvector(qvec), "k": k}).mappings().all()
    return [dict(r) for r in rows]


def _bm25(conn: Connection, query: str, where: str, params: dict, k: int) -> list[dict]:
    """Okapi BM25 over the stemmed terms Postgres extracted (see store.refresh_bm25).
    Document frequencies come from the whole index."""
    rows = conn.execute(text(f"""
        WITH c AS (SELECT n, avg_len FROM bm25_corpus),
        q AS MATERIALIZED (
            SELECT b.lexeme, ln(1 + (c.n - b.df + 0.5)::float8 / (b.df + 0.5)::float8) AS idf
            FROM unnest(tsvector_to_array(to_tsvector('english', :qt))) u(lexeme) JOIN bm25_terms b USING (lexeme), c
        ),
        allowed AS MATERIALIZED (
            SELECT r.chunk_id, (l.len / c.avg_len)::float8 AS rel_len
            FROM rag_chunks r JOIN bm25_chunks l ON l.chunk_id = r.chunk_id, c WHERE {where}
        ),
        s AS (
            SELECT t.chunk_id, sum(q.idf * t.tf * CAST(:k1 + 1 AS float8)
                   / (t.tf + CAST(:k1 AS float8) * (1 - CAST(:b AS float8) + CAST(:b AS float8) * a.rel_len))) AS score
            FROM q JOIN doc_chunk_terms t USING (lexeme) JOIN allowed a ON a.chunk_id = t.chunk_id
            GROUP BY t.chunk_id ORDER BY score DESC, t.chunk_id LIMIT :k
        )
        SELECT {_FIELDS}, s.score FROM s JOIN rag_chunks r ON r.chunk_id = s.chunk_id ORDER BY s.score DESC, r.chunk_id
    """), params | {"qt": query, "k": k, "k1": BM25_K1, "b": BM25_B}).mappings().all()
    return [dict(r) for r in rows]


def rrf(*ranked: list[dict], k: int = RRF_K) -> list[dict]:
    """Reciprocal Rank Fusion: score = sum over lists of 1 / (k + rank)."""
    scores: dict[int, float] = {}
    rows: dict[int, dict] = {}
    for lst in ranked:
        for rank, r in enumerate(lst, start=1):
            scores[r["chunk_id"]] = scores.get(r["chunk_id"], 0.0) + 1.0 / (k + rank)
            rows.setdefault(r["chunk_id"], r)
    return [rows[c] | {"score": s} for c, s in sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))]


def split_coverage(conn: Connection, symbols: list[str] | None) -> tuple[list[str], list[NoDocuments]]:
    """(covered symbols, reasons for the others). Unknown symbols are an error."""
    cos = {r.symbol: (r.name, r.doc_coverage) for r in conn.execute(text("SELECT symbol, name, doc_coverage FROM companies"))}
    if symbols is None:
        symbols = sorted(s for s, (_, cov) in cos.items() if cov)
    unknown = [s for s in symbols if s not in cos]
    if unknown:
        raise ValueError(f"unknown symbols: {unknown}")
    return ([s for s in symbols if cos[s][1]],
            [NoDocuments(symbol=s, reason=no_documents_reason(cos[s][0])) for s in symbols if not cos[s][1]])


class IndexModelMismatch(RuntimeError):
    """The stored vectors come from a different embedder than the one embedding the query."""


_INDEX_CHECKED: set[tuple[str | None, str]] = set()


def check_index_model(conn: Connection, model: str = EMBED_MODEL) -> None:
    """Dense search is meaningless if the index was embedded with another model (e.g. FINSIGHT_EMBED_MODEL was
    switched without re-embedding). A passing check is remembered per process, database and model."""
    key = (conn.engine.url.database, model)
    if key in _INDEX_CHECKED:
        return
    rows = conn.execute(text("SELECT embed_model, count(*) AS n FROM rag_chunks WHERE embedding IS NOT NULL GROUP BY 1")).all()
    other = [r for r in rows if r.embed_model != model]
    if other:
        found = ", ".join(f"{r.embed_model}: {r.n}" for r in other)
        raise IndexModelMismatch(f"query model is {model}, but chunks were embedded with {found}; "
                                 "re-embed the index (scripts/build_doc_index.py) or unset FINSIGHT_EMBED_MODEL")
    if rows:                                  # an empty index proves nothing yet
        _INDEX_CHECKED.add(key)


def search(conn: Connection, query: str, symbols: list[str], *, k: int, method: Method, as_of: date | None = None,
           doc_types: list[str] | None = None, embed: Callable[[str], object] = embed_query) -> list[dict]:
    """Ranked rows for one query over covered ``symbols`` (callers must have checked coverage)."""
    where, params = _filters(symbols, as_of, doc_types)
    if method in ("dense", "hybrid") and embed is embed_query:
        check_index_model(conn)
    if method == "dense":
        return _dense(conn, embed(query), where, params, k)
    if method == "bm25":
        return _bm25(conn, query, where, params, k)
    if method == "hybrid":
        depth = max(k, CANDIDATES)
        return rrf(_dense(conn, embed(query), where, params, depth), _bm25(conn, query, where, params, depth))[:k]
    raise ValueError(f"unknown method {method!r}")


def to_hits(rows: list[dict]) -> list[Hit]:
    return [Hit(**{**r, "score": float(r["score"])}) for r in rows]


def retrieve(conn: Connection, query: str, symbols: list[str] | None = None, *, k: int = 10,
             method: Method = "dense", as_of: date | None = None, doc_types: list[str] | None = None,
             embed: Callable[[str], object] = embed_query) -> RetrievalResult:
    """Top-k chunks for ``query`` from the documents of ``symbols`` (default: every covered company)."""
    covered, not_cov = split_coverage(conn, symbols)
    if not covered:
        return RetrievalResult(status="no_documents", method=method, not_covered=not_cov)
    rows = search(conn, query, covered, k=k, method=method, as_of=as_of, doc_types=doc_types, embed=embed)
    return RetrievalResult(status="ok", method=method, not_covered=not_cov, hits=to_hits(rows))
