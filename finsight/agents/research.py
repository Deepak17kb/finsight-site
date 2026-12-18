"""Research Agent: retrieval over annual reports and call transcripts (Phase 2 pipeline, default configuration).

Only companies with documents are searched (``split_coverage`` again, as a second guard after the Planner).
Each source page becomes one piece of evidence with its page citation and document SHA-256.

Retrieval confidence (the reranker's score for the best passage of the weakest company) is recorded, not used to
abstain. The 0.30 threshold was set on synthetic, passage-specific development questions; natural questions score far
lower on relevant passages (the brief's own example, "How did Infosys's margins change over two years, and what did
management say?", tops out at 0.06 with on-topic CFO remarks, while "Infosys operating margin commentary" scores
0.75). Its job, catching a question asked of the wrong company's documents, is done by code here: retrieval is
restricted to the companies the question names. Whether the passages answer the question is left to the Writer,
which must refuse when they do not, and every figure is checked by the Verifier (ADR-011).
"""

from __future__ import annotations

import time
from datetime import date

from sqlalchemy import Connection

from finsight.agents.schemas import Evidence, LLMCall, Task, ToolCall
from finsight.rag.answer import build_sources
from finsight.rag.pipeline import CONFIGS, LOW_CONFIDENCE_BELOW, run
from finsight.rag.rerank import RERANK_MODEL

RAG_CONFIG = "hybrid+rerank"
MAX_SOURCES = 6


def _label(h) -> str:
    doc = (f"FY{h.fiscal_year} annual report" if h.doc_type == "annual_report"
           else f"Q{h.fiscal_quarter} FY{h.fiscal_year} earnings call")
    return f"{h.symbol} {doc}, page {h.page}" + (f" ({h.section})" if h.section else "")


def research_tool(conn: Connection, task: Task, as_of: date | None) -> tuple[list[Evidence], ToolCall, list[LLMCall]]:
    t0 = time.time()
    cfg = CONFIGS[RAG_CONFIG]
    res = run(conn, task.question, task.symbols or None, cfg, k=20, as_of=as_of)
    detail = {"config": RAG_CONFIG, "rerank_model": RERANK_MODEL, "status": res.status, "top_score": res.top_score,
              "low_confidence_below": LOW_CONFIDENCE_BELOW, "queries": res.queries,
              "not_covered": [n.symbol for n in res.not_covered]}
    if res.status == "no_documents":
        return [], ToolCall(agent="research", tool="rag", input={"question": task.question, "symbols": task.symbols},
                            ok=True, seconds=round(time.time() - t0, 2), detail=detail), []
    low = res.top_score is not None and res.top_score < LOW_CONFIDENCE_BELOW
    detail["confidence"] = "low" if low else "ok"          # recorded only (see the module docstring)
    first = {}
    for h in res.hits:
        first.setdefault((h.path, h.page), h)
    out = []
    for s in build_sources(conn, res.hits, limit=MAX_SOURCES):
        h = first[(s.path, s.page)]
        out.append(Evidence(id="", agent="research", tool="rag", symbols=[h.symbol], kind="document", label=_label(h),
                            text=s.text, citation=s.citation, doc_sha256=s.doc_sha256, chunk_ids=s.chunk_ids,
                            injection_suspect=s.injection_suspect))
    return out, ToolCall(agent="research", tool="rag", input={"question": task.question, "symbols": task.symbols},
                         ok=True, seconds=round(time.time() - t0, 2), detail=detail), []
