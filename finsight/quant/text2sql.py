"""Question -> SQL with an LLM (base, fine-tuned or hosted), using the same prompt as the fine-tune."""

from __future__ import annotations

import re

from finsight.llm import complete_text
from finsight.quant.sql import schema_prompt


_START = re.compile(r"\bselect\b|\bwith\s+\w+\s+as\s*\(", re.I)     # prose "with the ..." is not a CTE


def extract_sql(reply: str) -> str:
    """The SQL statement in a model reply: code fences removed, from the first SELECT or CTE,
    up to the first ';' or blank line (models that explain themselves put prose after one)."""
    t = re.sub(r"```(?:sql|postgresql)?", "", reply, flags=re.I).strip()
    m = _START.search(t)
    if not m:
        return t
    t = t[m.start():]
    t = t.split(";")[0]
    return re.split(r"\n\s*\n", t)[0].strip()


MAX_TOKENS = 1024     # same for every model; base models that reason in prose first need the room


def generate_sql(question: str, provider: str = "ollama", model: str | None = None,
                 max_tokens: int = MAX_TOKENS) -> tuple[str, float]:
    """(SQL, seconds). Every model gets the same prompt as the fine-tune's training data.

    Local Qwen3 models (base and fine-tune) get the training format with thinking off, sent raw
    by finsight.llm (Ollama's stock qwen3 template forces a <think> block). Any <think> block that
    does appear is removed by complete_text.
    """
    text, rep = complete_text(schema_prompt(), question, provider=provider, model=model,
                              max_tokens=max_tokens)
    return extract_sql(text), rep.seconds
