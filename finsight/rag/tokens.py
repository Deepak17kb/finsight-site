"""Token counts for the embedding model (bge-small-en-v1.5), used to size chunks.

The embedder and the reranker both cut input at 512 tokens, so sizes have to be
counted in tokens: a 229-word table of figures can be 700 of them.
"""

from __future__ import annotations

from functools import lru_cache


@lru_cache(maxsize=1)
def _tokenizer():
    from transformers import AutoTokenizer

    from finsight.rag.embed import EMBED_MODEL

    tok = AutoTokenizer.from_pretrained(EMBED_MODEL)
    tok.model_max_length = 10**9        # counting only; never warn or truncate
    return tok


@lru_cache(maxsize=200_000)
def count_tokens(text: str) -> int:
    return len(_tokenizer()(text, add_special_tokens=False)["input_ids"])
