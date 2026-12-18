"""Pydantic contracts between the agents (CLAUDE.md Phase 5). Every agent input and output is one of these,
and the audit trail stores them as JSON."""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, Field

from finsight.rag.answer import Calculation

AgentName = Literal["quant", "research", "model"]
Intent = Literal["financials", "ratios", "prices", "governance", "documents", "red_flags", "results_reaction",
                 "credibility", "evasiveness", "report_change", "call_diff"]
RefusalReason = Literal["future_period", "no_documents", "not_in_data", "speculative", "unverified"]
Status = Literal["answered", "partial", "refused"]


class Task(BaseModel):
    agent: AgentName
    tool: Literal["sql", "ratios", "rag", "red_flags", "results_reaction", "credibility", "evasiveness",
                  "report_change", "call_diff"]
    symbols: list[str] = []          # empty = no company named (the whole universe, or every covered company)
    question: str


class Abstention(BaseModel):
    """A part of the question FinSight will not answer, decided by code (never by an LLM)."""
    symbols: list[str]
    reason: RefusalReason
    text: str


class Plan(BaseModel):
    question: str
    as_of: date | None = None
    symbols: list[str] = []          # companies named in the question
    segment: str | None = None       # a segment named instead of companies
    covered: list[str] = []          # named companies with documents (doc_coverage)
    not_covered: list[str] = []
    intents: list[Intent] = []
    tasks: list[Task] = []
    abstentions: list[Abstention] = []
    refusal: Abstention | None = None     # the whole question is refused before any tool runs
    router: Literal["rules", "rules+llm"] = "rules"


class Evidence(BaseModel):
    """One tool output, as the Writer sees it. ``id`` is what the answer cites: Q = quant, R = research, M = model."""
    id: str
    agent: AgentName
    tool: str
    symbols: list[str] = []
    kind: Literal["numbers", "document", "engine"]   # only 'document' evidence may carry what management said
    label: str
    text: str
    citation: str                     # path#page=N for pages; the SQL or engine name otherwise
    sql: str | None = None
    doc_sha256: str | None = None
    chunk_ids: list[int] = []
    injection_suspect: bool = False


class ToolCall(BaseModel):
    agent: AgentName
    tool: str
    input: dict
    ok: bool
    seconds: float
    evidence_ids: list[str] = []
    error: str | None = None
    detail: dict = {}                 # e.g. SQL model used, retrieval confidence, connection used


class LLMCall(BaseModel):
    step: Literal["router", "sql", "writer"]
    provider: str
    model: str
    seconds: float
    cached: bool
    prompt_chars: int
    reply_chars: int


class Draft(BaseModel):
    answerable: bool
    refusal_reason: Literal["none", "future_period", "not_in_data", "speculative"]
    answer: str = Field(description="1 to 6 sentences; every sentence ends with the evidence ids it uses, like [Q1] or [R2, M1]")
    calculations: list[Calculation]


class Verdict(BaseModel):
    ok: bool
    text: str                         # the answer with calculations filled in
    cited: list[str] = []
    problems: list[str] = []


class DraftRecord(BaseModel):
    attempt: int
    model: str
    draft: Draft
    verdict: Verdict | None = None


class FinalAnswer(BaseModel):
    answer_id: int | None = None
    question: str
    status: Status
    text: str
    refusal_reason: RefusalReason | None = None
    abstentions: list[Abstention] = []
    sources: list[Evidence] = []      # the evidence the answer cites
    problems: list[str] = []          # Verifier rejections on the way (audit)
    attempts: int = 0
    seconds: float = 0.0
