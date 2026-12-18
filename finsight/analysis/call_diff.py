"""Earnings-call diff: what changed in management's call versus the previous quarter's (Phase 5 feature).

Three parts, all from code and stored data (no LLM):
1. Guidance revisions: guidance items (Phase 4 credibility table, each checked against its quote) stated on both
   calls for the same metric, basis and year, and whether the range moved; plus guidance new on this call.
2. Tone: the share of management sentences the Phase 3 sentiment model labels positive and negative, on each call.
3. Topics: management passages of the newer call with the least similar counterpart in the older one (embedding
   cosine), and the reverse (topics no longer discussed). Ranked, not thresholded: "least similar" is not proof
   that a topic is new.
Point in time: only calls public on ``as_of`` are used.
"""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd
from sqlalchemy import Connection, text

from finsight.models import sentiment


def calls(conn: Connection, symbol: str, as_of: date | None = None) -> list[dict]:
    return [dict(r) for r in conn.execute(text("""
        SELECT doc_id, path, fiscal_year, fiscal_quarter, known_at, event_date FROM documents
        WHERE symbol = :s AND doc_type = 'concall_transcript' AND is_current
          AND (CAST(:d AS date) IS NULL OR known_at <= :d)
        ORDER BY fiscal_year, fiscal_quarter"""), {"s": symbol, "d": as_of}).mappings()]


def _mgmt_chunks(conn: Connection, path: str) -> pd.DataFrame:
    df = pd.read_sql(text("""SELECT page, text, speakers, embedding::text AS e FROM rag_chunks
                             WHERE path = :p AND chunk_type = 'text' AND 'management' = ANY(roles) AND embedding IS NOT NULL
                             ORDER BY ord"""), conn, params={"p": path})
    if df.empty:
        return df
    v = np.stack(df["e"].map(lambda s: np.array(s.strip("[]").split(","), dtype=np.float32)).to_list())
    df["v"] = list(v / np.linalg.norm(v, axis=1, keepdims=True))
    return df.drop(columns="e")


def _least_matched(a: pd.DataFrame, b: pd.DataFrame, top: int) -> list[dict]:
    sims = np.stack(a["v"].to_list()) @ np.stack(b["v"].to_list()).T
    a = a.assign(best=sims.max(axis=1), words=a["text"].str.split().str.len())
    a = a[a["words"] >= 40]                     # short turns ("Thank you", one-liners) are not topics
    return [{"page": int(r.page), "speakers": list(r.speakers or []), "best_match": round(float(r.best), 3),
             "text": r.text[:320]} for r in a.nsmallest(top, "best").itertuples()]


def guidance_changes(conn: Connection, new_doc: int, old_doc: int) -> list[dict]:
    g = pd.read_sql(text("""SELECT doc_id, metric, basis, target_fy, low, high, page, quote FROM guidance_items
                            WHERE kind = 'guidance' AND doc_id = ANY(:d)"""), conn, params={"d": [new_doc, old_doc]})
    out = []
    key = ["metric", "basis", "target_fy"]
    new, old = g[g.doc_id == new_doc], g[g.doc_id == old_doc]
    for k, n in new.groupby(key):
        o = old[(old.metric == k[0]) & (old.basis == k[1]) & (old.target_fy == k[2])]
        nr = n.iloc[0]
        item = {"metric": k[0], "basis": k[1], "target_fy": int(k[2]), "now": f"{float(nr.low):g}% to {float(nr.high):g}%",
                "page": int(nr.page), "quote": nr.quote[:200]}
        if o.empty:
            item["change"] = "new on this call"
        else:
            orow = o.iloc[0]
            same = float(orow.low) == float(nr.low) and float(orow.high) == float(nr.high)
            item |= {"before": f"{float(orow.low):g}% to {float(orow.high):g}%", "before_page": int(orow.page),
                     "change": "unchanged" if same else "revised"}
        out.append(item)
    return out


def tone(conn: Connection, path: str) -> dict | None:
    if not sentiment.available():
        return None
    from finsight.analysis.evasiveness import turns

    sents = [s for t in turns(conn, path) if t.role == "management" for s in sentiment.sentences(t.text)]
    labels = sentiment.classify(sents)
    n = len(labels)
    return {"sentences": n, "positive": round(labels.count("positive") / n, 3) if n else None,
            "negative": round(labels.count("negative") / n, 3) if n else None}


def compare_calls(conn: Connection, symbol: str, *, fiscal_year: int | None = None, fiscal_quarter: int | None = None,
                  as_of: date | None = None, top: int = 4) -> dict | None:
    """The chosen call (default: the latest public on as_of) against the call before it. None if there is none."""
    cs = calls(conn, symbol, as_of)
    idx = len(cs) - 1
    if fiscal_year is not None:
        idx = next((i for i, c in enumerate(cs) if c["fiscal_year"] == fiscal_year
                    and (fiscal_quarter is None or c["fiscal_quarter"] == fiscal_quarter)), -1)
    if idx < 1:
        return None
    new, old = cs[idx], cs[idx - 1]
    a, b = _mgmt_chunks(conn, new["path"]), _mgmt_chunks(conn, old["path"])
    label = lambda c: f"Q{c['fiscal_quarter']} FY{c['fiscal_year']}"                       # noqa: E731
    out = {"symbol": symbol, "call": label(new), "previous": label(old), "path": new["path"], "previous_path": old["path"],
           "published": str(new["known_at"]), "guidance": guidance_changes(conn, new["doc_id"], old["doc_id"]),
           "tone": {"call": tone(conn, new["path"]), "previous": tone(conn, old["path"])}}
    if not a.empty and not b.empty:
        out["new_topics"] = _least_matched(a, b, top)
        out["dropped_topics"] = _least_matched(b, a, max(2, top // 2))
    return out
