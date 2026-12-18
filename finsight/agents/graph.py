"""The FinSight supervisor graph (LangGraph).

planner -> supervisor -> {quant | research | model}* -> supervisor -> writer -> verifier -> (writer | finalize)

The supervisor hands out the Planner's tasks one at a time; when none are left it sends the evidence to the
Writer, or straight to finalize when there is nothing to write from. The Verifier sends a rejected draft back
to the Writer with the problems named, at most MAX_RETRIES times; then FinSight abstains.

``ask()`` runs the graph and stores the audit record (finsight/audit/trail.py).
"""

from __future__ import annotations

import re
import time
from collections.abc import Iterator
from datetime import date
from typing import Any, TypedDict

from langgraph.graph import END, StateGraph
from sqlalchemy import Connection, text

from finsight import tracing
from finsight.agents import model as model_agent
from finsight.agents import quant, research
from finsight.agents.planner import latest_reported_year, plan as make_plan
from finsight.agents.schemas import (Abstention, DraftRecord, Evidence, FinalAnswer, LLMCall, Plan, Task, ToolCall)
from finsight.agents.verifier import VERIFIER_VERSION, sentences, unsupported_figures, verify
from finsight.agents.writer import write
from finsight.llm import LLMError
from finsight.rag.answer import asks_future_year

MAX_RETRIES = 2
NO_DOCS_SENTENCE = re.compile(r"\bno (annual reports?|documents?|(call )?transcripts?)\b", re.I)
PREFIX = {"quant": "Q", "research": "R", "model": "M"}


class State(TypedDict, total=False):
    question: str
    as_of: date | None
    t0: float
    plan: Plan
    pending: list[Task]
    evidence: list[Evidence]
    tool_calls: list[ToolCall]
    llm_calls: list[LLMCall]
    drafts: list[DraftRecord]
    abstentions: list[Abstention]
    writer_failed: bool
    final: FinalAnswer


def _numbered(existing: list[Evidence], new: list[Evidence]) -> list[Evidence]:
    out = list(existing)
    for e in new:
        n = sum(x.agent == e.agent for x in out) + 1
        out.append(e.model_copy(update={"id": f"{PREFIX[e.agent]}{n}"}))
    return out


def _tool_step(task: Task) -> tuple[str, str]:
    """Langfuse name and observation type for one tool call (stable, low-cardinality names)."""
    if task.agent == "research":
        return "research-retrieve", "retriever"
    return f"{task.agent}-{task.tool}", "tool"


def build(conn: Connection, *, use_llm_router: bool = True, root: Any = None):
    """The compiled graph. ``root`` is a tracing root (finsight.tracing.trace); each node becomes a child step."""
    names = dict(conn.execute(text("SELECT symbol, name FROM companies")).all())
    no_docs = {s for (s,) in conn.execute(text("SELECT symbol FROM companies WHERE NOT doc_coverage"))}

    def planner(s: State) -> dict:
        with tracing.step(root, "plan-question", "chain", input=s["question"]) as obs:
            p, rep = make_plan(conn, s["question"], as_of=s.get("as_of"), use_llm=use_llm_router)
            if obs is not None:
                obs.update(output={"symbols": p.symbols, "intents": list(p.intents), "router": p.router,
                                   "tasks": [f"{k.agent}.{k.tool}:{','.join(k.symbols)}" for k in p.tasks],
                                   "refusal": p.refusal.reason if p.refusal else None,
                                   "abstentions": [a.reason for a in p.abstentions]})
        calls = list(s.get("llm_calls", []))
        if rep is not None:
            calls.append(LLMCall(step="router", provider=rep.provider, model=rep.model, seconds=rep.seconds,
                                 cached=rep.cached, prompt_chars=len(s["question"]), reply_chars=len(rep.text)))
        return {"plan": p, "pending": list(p.tasks), "evidence": [], "tool_calls": [], "llm_calls": calls,
                "drafts": [], "abstentions": list(p.abstentions)}

    def run_tool(s: State) -> dict:
        task, rest = s["pending"][0], s["pending"][1:]
        as_of = s.get("as_of")
        name, kind = _tool_step(task)
        with tracing.step(root, name, kind, input={"symbols": task.symbols, "question": task.question}) as obs:
            if task.agent == "quant":
                ev, call, llm = (quant.sql_tool(conn, task) if task.tool == "sql"
                                 else quant.ratios_tool(conn, task, as_of))
            elif task.agent == "research":
                ev, call, llm = research.research_tool(conn, task, as_of)
            else:
                ev, call, llm = model_agent.model_tool(conn, task, as_of)
            if obs is not None:
                obs.update(output={"evidence": len(ev), "ok": call.ok, "error": call.error,
                                   "detail": call.detail},
                           **({} if call.ok else {"level": "WARNING", "status_message": (call.error or "")[:300]}))
        abst = list(s["abstentions"])
        evidence = _numbered(s["evidence"], ev)
        call.evidence_ids = [e.id for e in evidence[len(s["evidence"]):]]
        return {"pending": rest, "evidence": evidence, "tool_calls": [*s["tool_calls"], call],
                "llm_calls": [*s["llm_calls"], *llm], "abstentions": abst}

    def writer(s: State) -> dict:
        drafts = list(s["drafts"])
        problems = drafts[-1].verdict.problems if drafts and drafts[-1].verdict else None
        try:
            with tracing.step(root, "write-answer", "agent",
                              input={"evidence": [e.id for e in s["evidence"]], "problems": problems}) as obs:
                d, call = write(s["plan"], s["evidence"], names, problems)
                if obs is not None:
                    obs.update(output=d.model_dump(mode="json"))
        except LLMError as e:
            return {"drafts": drafts, "writer_failed": True,
                    "abstentions": [*s["abstentions"], Abstention(symbols=[], reason="unverified",
                                                                   text=f"No writer model was available ({str(e)[:120]}).")]}
        drafts.append(DraftRecord(attempt=len(drafts) + 1, model=f"{call.provider}/{call.model}", draft=d))
        return {"drafts": drafts, "llm_calls": [*s["llm_calls"], call]}

    def verifier(s: State) -> dict:
        drafts = list(s["drafts"])
        if drafts and drafts[-1].verdict is None and drafts[-1].draft.answerable:
            with tracing.step(root, "verify-draft", "guardrail", input=drafts[-1].draft.answer) as obs:
                v = verify(drafts[-1].draft, s["evidence"], question=s["question"], no_docs=no_docs)
                if obs is not None:
                    obs.update(output={"ok": v.ok, "problems": v.problems, "cited": v.cited},
                               **({} if v.ok else {"level": "WARNING", "status_message": "; ".join(v.problems)[:300]}))
            drafts[-1] = drafts[-1].model_copy(update={"verdict": v})
        return {"drafts": drafts}

    def finalize(s: State) -> dict:
        return {"final": _final(conn, s)}

    def route_supervisor(s: State) -> str:
        if s["plan"].refusal is not None:
            return "finalize"
        if s["pending"]:
            return "tool"
        return "writer" if s["evidence"] else "finalize"

    def route_verifier(s: State) -> str:
        if not s["drafts"] or s.get("writer_failed"):
            return "finalize"
        last = s["drafts"][-1]
        if not last.draft.answerable or (last.verdict and last.verdict.ok):
            return "finalize"
        return "writer" if len(s["drafts"]) <= MAX_RETRIES else "finalize"

    g = StateGraph(State)
    g.add_node("planner", planner)
    g.add_node("supervisor", lambda s: {})
    g.add_node("tool", run_tool)
    g.add_node("writer", writer)
    g.add_node("verifier", verifier)
    g.add_node("finalize", finalize)
    g.set_entry_point("planner")
    g.add_edge("planner", "supervisor")
    g.add_conditional_edges("supervisor", route_supervisor, {"tool": "tool", "writer": "writer", "finalize": "finalize"})
    g.add_edge("tool", "supervisor")
    g.add_edge("writer", "verifier")
    g.add_conditional_edges("verifier", route_verifier, {"writer": "writer", "finalize": "finalize"})
    g.add_edge("finalize", END)
    return g.compile()


def _notes(abst: list[Abstention]) -> str:
    return " ".join(dict.fromkeys(a.text for a in abst))


def _final(conn: Connection, s: State) -> FinalAnswer:
    p, abst, ev = s["plan"], s.get("abstentions", []), s.get("evidence", [])
    secs = round(time.time() - s.get("t0", time.time()), 2)
    base = dict(question=s["question"], abstentions=abst, seconds=secs,
                problems=[q for d in s.get("drafts", []) if d.verdict for q in d.verdict.problems],
                attempts=len(s.get("drafts", [])))
    if p.refusal is not None:
        return FinalAnswer(status="refused", text=p.refusal.text, refusal_reason=p.refusal.reason, **base)
    drafts = s.get("drafts", [])
    if not drafts:
        reason = "unverified" if s.get("writer_failed") else abst[0].reason if abst else "not_in_data"
        errs = [c for c in s.get("tool_calls", []) if not c.ok]
        msg = _notes(abst) or ("FinSight's tools returned no data for this question." +
                               (" (A tool failed; see the audit record.)" if errs else ""))
        return FinalAnswer(status="refused", text=msg, refusal_reason=reason, **base)
    last = drafts[-1]
    if not last.draft.answerable:
        reason = last.draft.refusal_reason if last.draft.refusal_reason != "none" else "not_in_data"
        if reason == "not_in_data" and asks_future_year(s["question"], latest_reported_year(conn, p.symbols, p.as_of)):
            reason = "future_period"
        if any(a.reason == "no_documents" for a in abst) and reason in ("not_in_data", "future_period"):
            reason = "no_documents"         # the coverage decision made by code outranks the Writer's guess
        msg = last.draft.answer
        if unsupported_figures(msg, ev, s["question"]):
            msg = "The data FinSight holds does not answer this question."
        return FinalAnswer(status="refused", text=(msg + " " + _notes(abst)).strip(), refusal_reason=reason, **base)
    if last.verdict and last.verdict.ok:
        cited = [e for e in ev if e.id in last.verdict.cited]
        body = last.verdict.text
        if any(a.reason == "no_documents" for a in abst):        # the system's own note replaces the Writer's version
            body = " ".join(x for x in sentences(body) if not NO_DOCS_SENTENCE.search(x)) or body
        text_ = body + ("\n\n" + _notes(abst) if abst else "")
        return FinalAnswer(status="partial" if abst else "answered", text=text_, sources=cited, **base)
    return FinalAnswer(status="refused", refusal_reason="unverified", **base, text=(
        "FinSight could not verify an answer against its data, so it does not give one. " + _notes(abst)).strip())


def run(conn: Connection, question: str, *, as_of: date | None = None, use_llm_router: bool = True) -> dict[str, Any]:
    """Run the graph; returns the final state (no audit record)."""
    graph = build(conn, use_llm_router=use_llm_router)
    q = re.sub(r"\s+", " ", question).strip()
    return graph.invoke({"question": q, "as_of": as_of, "t0": time.time()}, {"recursion_limit": 60})


def _step_event(node: str, update: dict, t0: float) -> dict | None:
    """What one finished graph step did, for a live trace (JSON-ready). None for steps with nothing to show."""
    t = round(time.time() - t0, 2)
    if node == "planner":
        p: Plan = update["plan"]
        return {"event": "plan", "t": t, "symbols": p.symbols, "segment": p.segment, "covered": p.covered,
                "not_covered": p.not_covered, "intents": list(p.intents), "router": p.router,
                "tasks": [{"agent": k.agent, "tool": k.tool, "symbols": k.symbols} for k in p.tasks],
                "abstentions": [a.text for a in p.abstentions],
                "refusal": p.refusal.text if p.refusal else None}
    if node == "tool":
        c: ToolCall = update["tool_calls"][-1]
        return {"event": "tool", "t": t, "agent": c.agent, "tool": c.tool, "ok": c.ok, "seconds": c.seconds,
                "evidence_ids": c.evidence_ids, "error": c.error}
    if node == "writer":
        if update.get("writer_failed"):
            return {"event": "writer_failed", "t": t}
        d: DraftRecord = update["drafts"][-1]
        return {"event": "draft", "t": t, "attempt": d.attempt, "model": d.model, "answerable": d.draft.answerable}
    if node == "verifier":
        drafts: list[DraftRecord] = update["drafts"]
        if not drafts or drafts[-1].verdict is None:
            return None
        v = drafts[-1].verdict
        return {"event": "verdict", "t": t, "attempt": drafts[-1].attempt, "ok": v.ok, "problems": v.problems}
    return None


def stream(conn: Connection, question: str, *, as_of: date | None = None, use_llm_router: bool = True,
           record: bool = True, replay_of: int | None = None, session_id: str | None = None,
           source: str = "cli") -> Iterator[dict]:
    """Run the graph step by step. Yields one event per finished step (plan, each tool call, each draft and verdict),
    then ``{"event": "final", "answer": FinalAnswer}`` after the audit record is stored. The caller commits.
    With Langfuse keys set, the run is one trace (finsight/tracing.py); ``source`` (api, cli, eval) becomes a tag."""
    from finsight.audit.trail import record as save

    t0 = time.time()
    q = re.sub(r"\s+", " ", question).strip()
    tags = [source] + (["replay"] if replay_of else []) + (["as-of"] if as_of else [])
    with tracing.trace("answer-question", input={"question": q, "as_of": as_of.isoformat() if as_of else None},
                       session_id=session_id, tags=tags,
                       metadata={"use_llm_router": use_llm_router, "replay_of": replay_of,
                                 "verifier": VERIFIER_VERSION}) as root:
        graph = build(conn, use_llm_router=use_llm_router, root=root)
        state: dict[str, Any] = {}
        for mode, chunk in graph.stream({"question": q, "as_of": as_of, "t0": t0}, {"recursion_limit": 60},
                                        stream_mode=["updates", "values"]):
            if mode == "values":
                state = chunk
                continue
            for node, update in chunk.items():
                ev = _step_event(node, update or {}, t0)
                if ev:
                    yield ev
        final: FinalAnswer = state["final"]
        if record:
            final.answer_id = save(conn, state, use_llm_router=use_llm_router, replay_of=replay_of)
        if root is not None:
            root.update(output={"status": final.status, "text": final.text, "refusal_reason": final.refusal_reason,
                                "sources": [e.id for e in final.sources]},
                        metadata={"answer_id": final.answer_id, "attempts": final.attempts, "seconds": final.seconds})
    yield {"event": "final", "answer": final}


def ask(conn: Connection, question: str, *, as_of: date | None = None, use_llm_router: bool = True,
        record: bool = True, replay_of: int | None = None, session_id: str | None = None,
        source: str = "cli") -> FinalAnswer:
    """Answer a question and (by default) store its audit record. The caller commits."""
    final = None
    for ev in stream(conn, question, as_of=as_of, use_llm_router=use_llm_router, record=record, replay_of=replay_of,
                     session_id=session_id, source=source):
        if ev["event"] == "final":
            final = ev["answer"]
    assert final is not None
    return final
