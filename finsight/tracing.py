"""Langfuse tracing for agent runs (optional; a no-op without keys).

One trace per question:

    answer-question (agent)            root: question in, final answer out; session/user/tags on every span
      plan-question (chain)            the Planner
        route-question (generation)    the local router model, when it runs
      quant-sql (tool) / research-retrieve (retriever) / model-<tool> (tool)
        write-sql (generation)
      write-answer (agent) > write-answer-llm (generation)
      verify-draft (guardrail)

Parents are passed explicitly (a ContextVar set inside each graph node), not through OpenTelemetry's ambient
context: ``graph.stream`` is a generator that the API resumes on different threads, and an attached context would
not survive that. Trace-level attributes are re-applied with ``propagate_attributes`` around each child's
creation, because Langfuse's span processor reads them from the context at span start.

Off when LANGFUSE_PUBLIC_KEY / LANGFUSE_SECRET_KEY are missing or FINSIGHT_TRACING=0 (tests set this).
LANGFUSE_HOST is accepted as an alias of LANGFUSE_BASE_URL. Tracing failures never break an answer.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any

from finsight.config import get_settings

log = logging.getLogger(__name__)
ENVIRONMENT = os.getenv("FINSIGHT_ENV", "development")
_client: Any = None
_checked = False


@dataclass
class _Scope:
    obs: Any                                   # Langfuse observation (or None when tracing is off)
    attrs: dict = field(default_factory=dict)  # trace-level attributes for propagate_attributes
    name: str = ""


_current: ContextVar[_Scope | None] = ContextVar("finsight_trace_scope", default=None)


def enabled() -> bool:
    get_settings()                                               # loads .env
    if os.getenv("FINSIGHT_TRACING", "1") == "0":
        return False
    return bool(os.getenv("LANGFUSE_PUBLIC_KEY") and os.getenv("LANGFUSE_SECRET_KEY"))


def client():
    """The Langfuse client, or None when tracing is off or the SDK cannot start."""
    global _client, _checked
    if _checked:
        return _client
    _checked = True
    if not enabled():
        return None
    if not os.getenv("LANGFUSE_BASE_URL") and os.getenv("LANGFUSE_HOST"):
        os.environ["LANGFUSE_BASE_URL"] = os.environ["LANGFUSE_HOST"]
    try:
        from langfuse import Langfuse
        _client = Langfuse(environment=ENVIRONMENT)
    except Exception as e:                                       # never let tracing break an answer
        log.warning("Langfuse disabled: %s", e)
        _client = None
    return _client


def reset() -> None:
    """Forget the client (tests)."""
    global _client, _checked
    _client, _checked = None, False


def flush() -> None:
    c = client()
    if c is not None:
        try:
            c.flush()
        except Exception as e:
            log.warning("Langfuse flush failed: %s", e)


def _start(parent: _Scope, name: str, as_type: str, **kw) -> Any:
    from langfuse import propagate_attributes
    with propagate_attributes(**parent.attrs):
        return parent.obs.start_observation(name=name, as_type=as_type, **kw)


@contextmanager
def trace(name: str, *, input: Any = None, session_id: str | None = None, user_id: str | None = None,
          tags: list[str] | None = None, metadata: dict | None = None) -> Iterator[Any]:
    """Root observation of one trace. Yields the observation (None when off); set its output with ``.update``."""
    c = client()
    if c is None:
        yield None
        return
    attrs = {k: v for k, v in dict(trace_name=name, session_id=session_id, user_id=user_id, tags=tags,
                                   metadata={k: str(v) for k, v in (metadata or {}).items()}).items() if v}
    try:
        from langfuse import propagate_attributes
        with propagate_attributes(**attrs):
            obs = c.start_observation(name=name, as_type="agent", input=input)
    except Exception as e:
        log.warning("Langfuse trace start failed: %s", e)
        yield None
        return
    scope = _Scope(obs, attrs, name)
    try:
        yield _Root(scope)
    except BaseException as e:
        _safe(obs.update, level="ERROR", status_message=f"{type(e).__name__}: {e}"[:500])
        raise
    finally:
        _safe(obs.end)


class _Root:
    """Handle on the root observation; ``child`` opens a step under it."""

    def __init__(self, scope: _Scope):
        self.scope = scope

    def update(self, **kw) -> None:
        _safe(self.scope.obs.update, **kw)

    @property
    def trace_id(self) -> str | None:
        return getattr(self.scope.obs, "trace_id", None)


@contextmanager
def step(root: _Root | None, name: str, as_type: str = "span", *, input: Any = None) -> Iterator[Any]:
    """One graph step under the root. LLM calls made inside it become its child generations."""
    if root is None:
        yield None
        return
    try:
        obs = _start(root.scope, name, as_type, input=input)
    except Exception as e:
        log.warning("Langfuse step start failed: %s", e)
        yield None
        return
    token = _current.set(_Scope(obs, root.scope.attrs, name))
    try:
        yield obs
    except BaseException as e:
        _safe(obs.update, level="ERROR", status_message=f"{type(e).__name__}: {e}"[:500])
        raise
    finally:
        _current.reset(token)
        _safe(obs.end)


class _Gen:
    def __init__(self, obs: Any):
        self.obs = obs

    def done(self, output: str, usage: dict | None = None) -> None:
        if self.obs is not None:
            _safe(self.obs.update, output=output, **({"usage_details": usage} if usage else {}))


@contextmanager
def generation(*, provider: str, model: str, system: str, prompt: str, cached: bool = False,
               max_tokens: int | None = None) -> Iterator[_Gen]:
    """One model call under the current step (a no-op outside a traced step). Call ``.done(output, usage)``.
    A reply served from FinSight's own cache is recorded with zero cost and no token usage."""
    parent = _current.get()
    if parent is None or parent.obs is None:
        yield _Gen(None)
        return
    try:
        obs = _start(parent, f"{parent.name}-llm", "generation", model=model,
                     input=[{"role": "system", "content": system}, {"role": "user", "content": prompt}],
                     metadata={"provider": provider, "cached": cached},
                     model_parameters={"temperature": 0, **({"max_tokens": max_tokens} if max_tokens else {})},
                     **({"cost_details": {"total": 0.0}} if cached else {}))
    except Exception as e:
        log.warning("Langfuse generation start failed: %s", e)
        yield _Gen(None)
        return
    try:
        yield _Gen(obs)
    except BaseException as e:
        _safe(obs.update, level="ERROR", status_message=f"{type(e).__name__}: {e}"[:500])
        raise
    finally:
        _safe(obs.end)


def _safe(fn, **kw) -> None:
    try:
        fn(**kw)
    except Exception as e:
        log.warning("Langfuse call failed: %s", e)
