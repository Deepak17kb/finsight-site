"""bge-small-en-v1.5 embeddings (384-d, L2-normalised -> cosine = dot product).

bge expects an instruction prefix on *queries* only, never on passages.
Passages are embedded with their context header (document, section or speaker)
because chunks are page-bounded and lose their surroundings; the stored ``text``
stays verbatim for citation.
"""

from __future__ import annotations

import os
from functools import lru_cache

import numpy as np
from sqlalchemy import Connection, text

BASE_EMBED_MODEL = "BAAI/bge-small-en-v1.5"
# A fine-tuned copy (Phase 3) can be selected with FINSIGHT_EMBED_MODEL=<path>; re-embed the index after switching
# (scripts/build_doc_index.py re-embeds every chunk whose embed_model differs).
EMBED_MODEL = os.getenv("FINSIGHT_EMBED_MODEL", BASE_EMBED_MODEL)
QUERY_PREFIX = "Represent this sentence for searching relevant passages: "
DIM = 384


@lru_cache(maxsize=1)
def get_model():
    import torch
    from sentence_transformers import SentenceTransformer

    return SentenceTransformer(EMBED_MODEL, device="cuda" if torch.cuda.is_available() else "cpu")


def embed_passages(texts: list[str], batch_size: int = 64) -> np.ndarray:
    return get_model().encode(texts, batch_size=batch_size, normalize_embeddings=True, show_progress_bar=False,
                              convert_to_numpy=True)


@lru_cache(maxsize=4096)
def _embed_query(q: str) -> tuple[float, ...]:
    return tuple(get_model().encode([QUERY_PREFIX + q], normalize_embeddings=True, convert_to_numpy=True)[0].tolist())


def embed_query(q: str) -> np.ndarray:
    return np.array(_embed_query(q))


def to_pgvector(v) -> str:
    return "[" + ",".join(f"{x:.6f}" for x in v) + "]"


def passage_text(context: str, body: str) -> str:
    return f"{context}\n{body}" if context else body


def embed_missing(conn: Connection, batch: int = 512, progress=None) -> int:
    """Embed every current chunk whose embedding is missing or from another model. Returns the count."""
    done = 0
    while True:
        rows = conn.execute(text("""
            SELECT ch.chunk_id, ch.context, ch.text
            FROM doc_chunks ch JOIN documents d ON d.doc_id = ch.doc_id AND d.is_current
            WHERE ch.embedding IS NULL OR ch.embed_model IS DISTINCT FROM :m
            ORDER BY ch.chunk_id LIMIT :n
        """), {"m": EMBED_MODEL, "n": batch}).all()
        if not rows:
            return done
        vecs = embed_passages([passage_text(r.context, r.text) for r in rows])
        conn.execute(text("UPDATE doc_chunks SET embedding = CAST(:e AS vector), embed_model = :m WHERE chunk_id = :i"),
                     [{"e": to_pgvector(v), "m": EMBED_MODEL, "i": r.chunk_id} for r, v in zip(rows, vecs)])
        done += len(rows)
        if progress:
            progress(done)
