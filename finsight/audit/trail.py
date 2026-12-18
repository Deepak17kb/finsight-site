"""Answer audit trail and replay (CLAUDE.md Phase 5).

``record`` stores, per answer: question, plan, every tool output the Writer saw (SQL text and rows, page text with
document SHA-256 and chunk ids, engine output), every LLM call (provider, model, seconds, cached), every draft with
the Verifier's verdict, prompt / chunker / reranker / rules versions, the git commit, and the final answer.

``replay(answer_id)`` runs the same question again (same ``as_of``) and compares it with the record, part by part.
LLM replies are cached by the full request (finsight/llm.py), so when the data and the code are unchanged the replay
reproduces the answer exactly; when something changed, the report says what (a restated figure, a re-indexed
document, a new prompt version, a different SQL result).
"""

from __future__ import annotations

import hashlib
import json
import subprocess
from datetime import date

from pydantic import BaseModel
from sqlalchemy import Connection, text

from finsight.agents.schemas import Evidence, FinalAnswer
from finsight.config import ROOT


def git_commit() -> str | None:
    try:
        out = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True, timeout=5)
        dirty = subprocess.run(["git", "status", "--porcelain", "--untracked-files=no"], cwd=ROOT, capture_output=True,
                               text=True, timeout=5).stdout.strip()
        return out.stdout.strip() + ("+dirty" if dirty else "") if out.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        return None


def versions() -> dict:
    from finsight.agents.planner import ROUTER_PROMPT_VERSION
    from finsight.agents.research import RAG_CONFIG
    from finsight.agents.verifier import VERIFIER_VERSION
    from finsight.agents.writer import WRITER_PROMPT_VERSION
    from finsight.analysis.credibility import CHECKS_VERSION
    from finsight.analysis.evasiveness import RULES_VERSION
    from finsight.analysis.governance_flags import RULES
    from finsight.rag.chunking import CHUNKER_VERSION
    from finsight.rag.embed import EMBED_MODEL
    from finsight.rag.rerank import RERANK_MODEL

    return {"router_prompt": ROUTER_PROMPT_VERSION, "writer_prompt": WRITER_PROMPT_VERSION, "verifier": VERIFIER_VERSION,
            "rag_config": RAG_CONFIG, "chunker": CHUNKER_VERSION, "embed_model": EMBED_MODEL,
            "rerank_model": RERANK_MODEL, "evasiveness_rules": RULES_VERSION, "credibility_checks": CHECKS_VERSION,
            "governance_rules": [r.__name__ for r in RULES], "git": git_commit()}


def _dump(items) -> str:
    return json.dumps([i.model_dump(mode="json") for i in items], ensure_ascii=False)


def record(conn: Connection, state: dict, *, use_llm_router: bool = True, replay_of: int | None = None) -> int:
    final: FinalAnswer = state["final"]
    ev: list[Evidence] = state.get("evidence", [])
    docs = {e.citation.split("#")[0]: e.doc_sha256 for e in ev if e.doc_sha256}
    settings = {"use_llm_router": use_llm_router,
                "routes": [{"step": c.step, "provider": c.provider, "model": c.model} for c in state.get("llm_calls", [])],
                "sql_connection": [c.detail.get("connection") for c in state.get("tool_calls", []) if c.tool == "sql"]}
    return conn.execute(text("""
        INSERT INTO answer_audit (replay_of, question, as_of, status, refusal_reason, final_text, plan, evidence,
                                  tool_calls, llm_calls, drafts, documents, chunk_ids, versions, settings)
        VALUES (:replay_of, :q, :as_of, :status, :reason, :text, CAST(:plan AS jsonb), CAST(:ev AS jsonb),
                CAST(:tools AS jsonb), CAST(:llm AS jsonb), CAST(:drafts AS jsonb), CAST(:docs AS jsonb), :chunks,
                CAST(:versions AS jsonb), CAST(:settings AS jsonb))
        RETURNING answer_id"""), {
        "replay_of": replay_of, "q": state["question"], "as_of": state.get("as_of"), "status": final.status,
        "reason": final.refusal_reason, "text": final.text, "plan": state["plan"].model_dump_json(),
        "ev": _dump(ev), "tools": _dump(state.get("tool_calls", [])), "llm": _dump(state.get("llm_calls", [])),
        "drafts": _dump(state.get("drafts", [])),
        "docs": json.dumps([{"path": p, "sha256": h} for p, h in sorted(docs.items())]),
        "chunks": sorted({c for e in ev for c in e.chunk_ids}), "versions": json.dumps(versions()),
        "settings": json.dumps(settings)}).scalar_one()


def load(conn: Connection, answer_id: int) -> dict:
    row = conn.execute(text("SELECT * FROM answer_audit WHERE answer_id = :i"), {"i": answer_id}).mappings().first()
    if row is None:
        raise KeyError(f"no answer {answer_id}")
    return dict(row)


class ReplayReport(BaseModel):
    answer_id: int
    replay_id: int | None
    identical: bool
    differences: list[str]
    final: FinalAnswer


def _h(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()[:12]


def compare(old: dict, new_state: dict) -> list[str]:
    """What differs between a stored record and a new run of the same question."""
    diffs: list[str] = []
    new_final: FinalAnswer = new_state["final"]
    old_plan, new_plan = old["plan"], new_state["plan"].model_dump(mode="json")
    for k in ("symbols", "covered", "not_covered", "intents", "tasks", "abstentions", "refusal"):
        if old_plan.get(k) != new_plan.get(k):
            diffs.append(f"plan.{k} changed")
    old_ev = {e["id"]: e for e in old["evidence"]}
    new_ev = {e.id: e for e in new_state.get("evidence", [])}
    for i in sorted(set(old_ev) | set(new_ev)):
        if i not in new_ev or i not in old_ev:
            diffs.append(f"evidence {i} {'missing now' if i not in new_ev else 'is new'}")
            continue
        o, n = old_ev[i], new_ev[i]
        if o.get("sql") != n.sql:
            diffs.append(f"evidence {i}: different SQL")
        if _h(o["text"]) != _h(n.text):
            diffs.append(f"evidence {i}: tool output changed ({o['label']})")
        if o.get("doc_sha256") != n.doc_sha256:
            diffs.append(f"evidence {i}: document version changed ({o.get('doc_sha256', '')[:12]} -> {(n.doc_sha256 or '')[:12]})")
    old_v, new_v = old["versions"], versions()
    for k in sorted(set(old_v) | set(new_v)):
        if k != "git" and old_v.get(k) != new_v.get(k):
            diffs.append(f"version {k}: {old_v.get(k)} -> {new_v.get(k)}")
    if old["status"] != new_final.status or old["refusal_reason"] != new_final.refusal_reason:
        diffs.append(f"status {old['status']}/{old['refusal_reason']} -> {new_final.status}/{new_final.refusal_reason}")
    if old["final_text"] != new_final.text:
        diffs.append("final text differs")
    return diffs


def documents_changed(conn: Connection, answer_id: int) -> list[str]:
    """Documents the answer read whose current version has a different SHA-256 (or is gone)."""
    out = []
    for d in load(conn, answer_id)["documents"]:
        now = conn.execute(text("SELECT sha256 FROM documents WHERE path = :p AND is_current"), {"p": d["path"]}).scalar()
        if now != d["sha256"]:
            out.append(f"{d['path']}: {d['sha256'][:12]} -> {(now or 'removed')[:12]}")
    return out


def replay(conn: Connection, answer_id: int, *, store: bool = True) -> ReplayReport:
    from finsight.agents.graph import run

    old = load(conn, answer_id)
    as_of = old["as_of"] if isinstance(old["as_of"], date) or old["as_of"] is None else date.fromisoformat(old["as_of"])
    st = run(conn, old["question"], as_of=as_of, use_llm_router=old["settings"].get("use_llm_router", True))
    diffs = compare(old, st)
    rid = record(conn, st, use_llm_router=old["settings"].get("use_llm_router", True), replay_of=answer_id) if store else None
    if rid is not None:
        st["final"].answer_id = rid
    return ReplayReport(answer_id=answer_id, replay_id=rid, identical=not diffs, differences=diffs, final=st["final"])
