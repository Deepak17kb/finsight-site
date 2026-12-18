"""Annual-report change detector (Phase 4), after "Lazy Prices" (Cohen, Malloy & Nguyen, J. Finance 2020).

Two levels:
  - document / section similarity between consecutive annual reports, as in the paper: cosine similarity of term
    frequencies and Jaccard similarity of word sets. Words only (numbers change every year by construction);
  - passages: each chunk of the newer report is matched to its most similar chunk anywhere in the older report
    (bge-small embeddings already in the RAG index). Below NEW_BELOW it has no close counterpart: new or
    substantially rewritten. The same in reverse finds removed passages. Every passage keeps its page.

Section kinds come from the chunk's section heading (risk, legal, MD&A). Headings differ across reports, so section
coverage is reported with every result. Only the 5 companies with PDFs are covered (CLAUDE.md section 4).
"""

from __future__ import annotations

import re

import numpy as np
import pandas as pd
from sklearn.feature_extraction.text import CountVectorizer
from sqlalchemy import text
from sqlalchemy.engine import Connection

NEW_BELOW = 0.85          # best-match cosine below this = no close counterpart in the other year
KINDS = {
    "risk": re.compile(r"risk", re.I),
    "legal": re.compile(r"litigation|legal proceeding|contingen|claims? against", re.I),
    "mdna": re.compile(r"management.{0,3}s? discussion|md\s?&\s?a|outlook|operating performance|business overview|"
                       r"financial performance|industry (structure|overview)", re.I),
}
WORDS = r"(?u)\b[a-zA-Z][a-zA-Z]+\b"


def kind_of(heading: str | None) -> str | None:
    for k, pat in KINDS.items():
        if isinstance(heading, str) and pat.search(heading):
            return k
    return None


def load_chunks(conn: Connection, symbol: str) -> pd.DataFrame:
    df = pd.read_sql(text("""SELECT fiscal_year, page, section_heading, text, embedding::text AS e, known_at, path
                             FROM rag_chunks WHERE symbol = :s AND doc_type = 'annual_report' AND chunk_type = 'text'
                             ORDER BY fiscal_year, page, ord"""), conn, params={"s": symbol})
    if df.empty:
        return df
    v = np.stack(df["e"].map(lambda s: np.array(s.strip("[]").split(","), dtype=np.float32)).to_list())
    df["v"] = list(v / np.linalg.norm(v, axis=1, keepdims=True))
    df["kind"] = df["section_heading"].map(kind_of)
    return df.drop(columns="e")


def similarity(a: str, b: str) -> dict[str, float]:
    """Lazy Prices measures on two texts: cosine of term-frequency vectors, Jaccard of word sets."""
    cv = CountVectorizer(token_pattern=WORDS, lowercase=True)
    m = cv.fit_transform([a, b]).astype(float)
    x, y = m.toarray()
    cos = float(x @ y / (np.linalg.norm(x) * np.linalg.norm(y))) if x.any() and y.any() else float("nan")
    sa, sb = x > 0, y > 0
    jac = float((sa & sb).sum() / (sa | sb).sum()) if (sa | sb).any() else float("nan")
    return {"cosine_tf": round(cos, 4), "jaccard": round(jac, 4)}


def _unmatched(new: pd.DataFrame, old: pd.DataFrame, below: float) -> pd.DataFrame:
    a, b = np.stack(new["v"].to_list()), np.stack(old["v"].to_list())
    sims = a @ b.T
    best = sims.argmax(axis=1)
    out = new.assign(best_sim=sims.max(axis=1), best_page=old["page"].to_numpy()[best])
    return out[out["best_sim"] < below].sort_values("best_sim")


def compare(conn: Connection, symbol: str, y0: int, y1: int, below: float = NEW_BELOW, top: int = 5) -> dict | None:
    """Changes from the FY y0 annual report to FY y1. None if either report is not indexed."""
    df = load_chunks(conn, symbol)
    if df.empty or not {y0, y1} <= set(df["fiscal_year"]):
        return None
    old, new = df[df["fiscal_year"] == y0], df[df["fiscal_year"] == y1]
    res = {"symbol": symbol, "from": f"FY{y0}", "to": f"FY{y1}",
           "documents": {str(y0): old["path"].iloc[0], str(y1): new["path"].iloc[0]},
           "published": {str(y0): str(old["known_at"].iloc[0]), str(y1): str(new["known_at"].iloc[0])},
           "whole_report": similarity(" ".join(old["text"]), " ".join(new["text"])), "sections": {}}
    added, removed = _unmatched(new, old, below), _unmatched(old, new, below)
    res["passages"] = {"new_or_rewritten": int(len(added)), "removed": int(len(removed)),
                       "share_new": round(len(added) / len(new), 3), "threshold": below}
    for k in KINDS:
        o, n = old[old["kind"] == k], new[new["kind"] == k]
        if len(o) < 3 or len(n) < 3:
            res["sections"][k] = {"coverage": f"{len(o)} / {len(n)} chunks: too few to compare"}
            continue
        ak = added[added["kind"] == k]
        res["sections"][k] = {
            "coverage": f"{len(o)} / {len(n)} chunks", **similarity(" ".join(o["text"]), " ".join(n["text"])),
            "new_or_rewritten": int(len(ak)),
            "examples": [{"page": int(r.page), "section": r.section_heading, "best_match_similarity": round(float(r.best_sim), 3),
                          "nearest_old_page": int(r.best_page), "text": r.text[:400]} for r in ak.head(top).itertuples()]}
    res["most_changed"] = [{"page": int(r.page), "section": r.section_heading, "kind": r.kind,
                            "best_match_similarity": round(float(r.best_sim), 3), "text": r.text[:300]}
                           for r in added.head(top).itertuples()]
    res["removed_examples"] = [{"page": int(r.page), "section": r.section_heading,
                                "best_match_similarity": round(float(r.best_sim), 3), "text": r.text[:300]}
                               for r in removed.head(top).itertuples()]
    return res
