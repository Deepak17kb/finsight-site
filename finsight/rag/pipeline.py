"""The retrieval ladder as named configurations (CLAUDE.md Phase 2).

dense -> bm25 -> hybrid -> hybrid+rerank -> +rewrite (multi-query, one search per company)
-> +corrective (check the result; search again in other words if it looks irrelevant).
"""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel
from sqlalchemy import Connection

from finsight.rag.retrieval import Hit, Method, NoDocuments, rrf, search, split_coverage, to_hits
from finsight.rag.rewrite import company_names, rewrite

from finsight.rag.rerank import BASE_RERANK_MODEL, RERANK_MODEL, TUNED_RERANK_MODEL

# Corrective RAG grades the result by the reranker's probability for the best passage. Thresholds depend on the
# reranker, because the fine-tune changed its score scale. All were set on the synthetic development set, never on
# an eval set (eval/dev/README.md, ADR-010). Low-confidence rule: the highest threshold that flags at most 5% of
# development questions asked of the right company. Base: 0.50 (2/150 flagged). Tuned v1 (2026-12-07): 0.30
# (6/150 right-company, 134/150 wrong-company flagged). Tuned v2 (2026-12-09, retrained without eval-set-3 pages):
# 0.30 kept, 5/150 right-company and 135/150 wrong-company flagged. The rule would allow up to 0.7 (7/150), but
# the score is only logged, never used to abstain (ADR-011), so the value was not changed.
THRESHOLDS = {BASE_RERANK_MODEL: (0.90, 0.50), TUNED_RERANK_MODEL: (0.90, 0.30)}   # (retry below, low confidence below)
RETRY_BELOW, LOW_CONFIDENCE_BELOW = THRESHOLDS.get(RERANK_MODEL, THRESHOLDS[BASE_RERANK_MODEL])


class RagConfig(BaseModel):
    name: str
    method: Method = "hybrid"
    rerank: bool = False
    rewrite: bool = False
    corrective: bool = False
    pool: int = 50              # candidates the reranker reads (per company)


CONFIGS: dict[str, RagConfig] = {c.name: c for c in [
    RagConfig(name="dense", method="dense"),
    RagConfig(name="bm25", method="bm25"),
    RagConfig(name="hybrid"),
    RagConfig(name="hybrid+rerank", rerank=True),
    RagConfig(name="hybrid+rerank+rewrite", rerank=True, rewrite=True),
    RagConfig(name="hybrid+rerank+rewrite+corrective", rerank=True, rewrite=True, corrective=True),
]}


class RagResult(BaseModel):
    status: Literal["ok", "no_documents"]
    config: str
    hits: list[Hit] = []
    not_covered: list[NoDocuments] = []
    queries: list[str] = []
    corrected: bool = False                          # a second search was made
    confidence: Literal["ok", "low"] | None = None   # corrective only; 'low' means the Writer should abstain
    top_score: float | None = None


def _interleave(lists: list[list[Hit]]) -> list[Hit]:
    """Round-robin across companies, so a comparison always sees each of them."""
    out: list[Hit] = []
    for i in range(max((len(x) for x in lists), default=0)):
        out.extend(x[i] for x in lists if i < len(x))
    return out


def run(conn: Connection, question: str, symbols: list[str] | None, config: RagConfig, *, k: int = 20,
        as_of: date | None = None) -> RagResult:
    covered, not_cov = split_coverage(conn, symbols)
    if not covered:
        return RagResult(status="no_documents", config=config.name, not_covered=not_cov)
    base = dict(status="ok", config=config.name, not_covered=not_cov)

    if not config.rerank:
        rows = search(conn, question, covered, k=k, method=config.method, as_of=as_of)
        return RagResult(**base, hits=to_hits(rows), queries=[question])

    from finsight.rag.rerank import rerank

    def candidates(queries: list[str], sym: list[str], depth: int) -> list[Hit]:
        lists = [search(conn, q, sym, k=depth, method=config.method, as_of=as_of) for q in queries]
        return to_hits((rrf(*lists) if len(lists) > 1 else lists[0])[:depth])

    # One search per company: in a shared pool the company with more on the topic crowds the other out.
    # (Up to the first eval run only the rewrite rungs did this; see ADR-009.)
    groups = [[s] for s in covered]
    names = company_names(conn) if config.rewrite else set()
    queries = [question, *(rewrite(question, names) if config.rewrite else [])]
    ranked = [rerank(question, candidates(queries, g, config.pool)) for g in groups]
    corrected = False
    top = min((r[0].score if r else 0.0 for r in ranked), default=0.0)      # the weakest company decides

    if config.corrective and top < RETRY_BELOW:
        more = rewrite(question, names, retry=True)
        if more:
            corrected = True
            queries += more
            for i, g in enumerate(groups):
                pool = {h.chunk_id: h for h in candidates(queries, g, config.pool * 2)}
                pool.update({h.chunk_id: h for h in ranked[i]})
                ranked[i] = rerank(question, list(pool.values()))
            top = min((r[0].score if r else 0.0 for r in ranked), default=0.0)

    hits = _interleave(ranked)[:k]
    conf = ("low" if top < LOW_CONFIDENCE_BELOW else "ok") if config.corrective else None
    return RagResult(**base, hits=hits, queries=queries, corrected=corrected, confidence=conf, top_score=top)
