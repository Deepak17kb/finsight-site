"""The page-cited eval sets, in one place, so every training-data page exclusion (rule 5) covers all of them.

Add a new eval file here and the embedder/reranker pairs, the reranker's hard negatives, the sentiment
candidates and their tests all exclude its pages automatically.
"""

from __future__ import annotations

import csv
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EVAL_FILES = [ROOT / "eval" / "questions.csv", ROOT / "eval" / "questions_new.csv", ROOT / "eval" / "questions_set3.csv",
              ROOT / "eval" / "questions_set4.csv"]


def eval_pages(neighbours: int = 0) -> set[tuple[str, int]]:
    """(source_file, page) of every page-cited eval row, plus `neighbours` pages either side."""
    out: set[tuple[str, int]] = set()
    for f in EVAL_FILES:
        if not f.exists():
            continue
        for r in csv.DictReader(open(f, encoding="utf-8-sig")):
            if r["page"].strip().isdigit():
                pg = int(r["page"])
                src = r["source_file"].replace("\\", "/")
                out |= {(src, pg + d) for d in range(-neighbours, neighbours + 1)}
    return out
