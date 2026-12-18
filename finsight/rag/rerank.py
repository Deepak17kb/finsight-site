"""Cross-encoder reranking with bge-reranker-base (MIT licence), on the GPU when there is one.

The reranker reads question and passage together, so it judges relevance far better
than comparing two separate vectors, but it is too slow to run on the whole index.
It therefore reorders the candidates the first stage found.
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from finsight.rag.embed import passage_text
from finsight.rag.retrieval import Hit

ROOT = Path(__file__).resolve().parents[2]
BASE_RERANK_MODEL = "BAAI/bge-reranker-base"
# Phase 3: the LoRA fine-tune (scripts/train_reranker.py) passed the dev-set adoption rule (recall@5 0.833 -> 0.927)
# and is the default when its files exist. 2026-12-09: retrained (v2) without the pages of eval set 3, which the first
# version had trained on (rule 5); dev recall@5 0.933. The first version is kept in F:\FinSight\models\bge-reranker-finsight-v1\ (backup copy). models/ is not in git: without them, the base model is used, and every
# result file records which one (rerank_model). FINSIGHT_RERANK_MODEL overrides both (e.g. =BAAI/bge-reranker-base).
TUNED_RERANK_MODEL = "models/bge-reranker-finsight"
RERANK_MODEL = os.getenv("FINSIGHT_RERANK_MODEL") or (
    TUNED_RERANK_MODEL if (ROOT / TUNED_RERANK_MODEL / "model.safetensors").exists() else BASE_RERANK_MODEL)
MAX_LENGTH = 512


def _location(name: str) -> str:
    """A path relative to the repo (as stored in results) or a Hugging Face model id."""
    local = ROOT / name
    return str(local) if local.exists() else name


@lru_cache(maxsize=1)
def get_reranker():
    import torch
    from sentence_transformers import CrossEncoder

    cuda = torch.cuda.is_available()
    return CrossEncoder(_location(RERANK_MODEL), max_length=MAX_LENGTH, device="cuda" if cuda else "cpu",
                        model_kwargs={"dtype": torch.float16} if cuda else {})


def scores(query: str, hits: list[Hit], batch_size: int = 32) -> list[float]:
    """Relevance probability (0..1) of each hit for the query."""
    if not hits:
        return []
    import torch

    out = get_reranker().predict([(query, passage_text(h.context, h.text)) for h in hits], batch_size=batch_size,
                                 activation_fn=torch.nn.Sigmoid(), show_progress_bar=False)
    return [float(x) for x in out]


def rerank(query: str, hits: list[Hit], k: int | None = None) -> list[Hit]:
    ranked = sorted(zip(scores(query, hits), hits), key=lambda sh: (-sh[0], sh[1].chunk_id))
    out = [h.model_copy(update={"score": s}) for s, h in ranked]
    return out[:k] if k else out
