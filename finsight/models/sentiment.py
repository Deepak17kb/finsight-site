"""Inference with the Phase 3 sentiment classifier (DeBERTa-v3-small fine-tune in models/sentiment/, gitignored).

Trained on sentences from management turns and annual reports (README "Sentiment classifier": nested-CV macro F1
0.750). Use it on the same kind of text. ``available()`` is False on a fresh clone without models/.
"""

from __future__ import annotations

import re
from functools import lru_cache

from finsight.config import ROOT

MODEL_DIR = ROOT / "models" / "sentiment"
MAX_LEN = 128                       # the training recipe's max_len (scripts/train_sentiment.py)
SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z])")


def available() -> bool:
    return (MODEL_DIR / "model.safetensors").exists()


@lru_cache(maxsize=1)
def _load():
    import torch
    from transformers import AutoModelForSequenceClassification, AutoTokenizer

    dev = "cuda" if torch.cuda.is_available() else "cpu"
    tok = AutoTokenizer.from_pretrained(MODEL_DIR)
    model = AutoModelForSequenceClassification.from_pretrained(MODEL_DIR).to(dev).eval()
    return tok, model, dev


def classify(texts: list[str], batch: int = 64) -> list[str]:
    """'negative' | 'neutral' | 'positive' for each text."""
    import torch

    if not texts:
        return []
    tok, model, dev = _load()
    labels = model.config.id2label
    out: list[str] = []
    with torch.no_grad():
        for i in range(0, len(texts), batch):
            enc = tok(texts[i:i + batch], truncation=True, max_length=MAX_LEN, padding=True, return_tensors="pt").to(dev)
            out += [labels[int(k)] for k in model(**enc).logits.argmax(-1).cpu()]
    return out


def sentences(text: str, min_words: int = 6) -> list[str]:
    return [s.strip() for s in SPLIT.split(text) if len(s.split()) >= min_words]
