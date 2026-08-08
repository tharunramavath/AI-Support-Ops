"""
Langfuse monitoring integration (v2 SDK, manual instrumentation).

The installed langfuse 2.60.x cannot use the LangChain ``CallbackHandler``
integration (it targets the removed ``langchain.callbacks`` module from
langchain 1.x), so we instrument via the low-level v2 API instead:

    trace ──> agent span (one per agent node)
                └──> LLM generation (model, tokens, cost)

The trace object is threaded to every workflow node through the graph state
dict (``__langfuse_trace``) so that the specialist agents running in the
``ThreadPoolExecutor`` workers still attach their spans to the right trace.
The active agent span is kept in a per-thread contextvar only, since each
agent both opens and closes its span within a single thread.
Everything degrades gracefully when Langfuse is not configured.
"""
from __future__ import annotations

import hashlib
from contextvars import ContextVar, Token
from typing import Any, Optional

import structlog
from langchain_core.messages import BaseMessage

from config.settings import get_settings

log = structlog.get_logger(__name__)

_langfuse = None

# Numeric mapping so Langfuse scores stay numeric (strings are rejected).
_PRIORITY_SCORE = {"critical": 4.0, "high": 3.0, "medium": 2.0, "low": 1.0}

# Tracks the active agent span for the current thread so that LLM calls made
# inside an agent are nested under its span. The trace itself travels via the
# workflow state (see agents/graph.py); this var only crosses function calls
# within the same thread, which is safe.
_current_span: ContextVar[Optional[Any]] = ContextVar(
    "langfuse_current_span", default=None
)


class SpanContext:
    """Wraps an open agent span plus the contextvar token needed to close it."""

    __slots__ = ("span", "_token")

    def __init__(self, span, token: Optional[Token]):
        self.span = span
        self._token = token

    def close(self, output: Any = None) -> None:
        if self.span is None:
            return
        try:
            if output is not None:
                try:
                    output, extra = output  # (output, metadata) tuple form
                    self.span.update(output=output, metadata=extra)
                except (TypeError, ValueError):
                    self.span.update(output=output)
            self.span.end()
        except Exception as exc:
            log.warning("langfuse_span_end_failed", error=str(exc))
        finally:
            if self._token is not None:
                _current_span.reset(self._token)


def _get_langfuse():
    global _langfuse
    if _langfuse is None:
        settings = get_settings()
        if not (settings.langfuse_public_key and settings.langfuse_secret_key):
            log.warning("langfuse_not_configured_tracing_disabled")
            return None
        try:
            from langfuse import Langfuse

            _langfuse = Langfuse(
                public_key=settings.langfuse_public_key,
                secret_key=settings.langfuse_secret_key,
                host=settings.langfuse_host,
            )
            log.info("langfuse_connected", host=settings.langfuse_host)
        except Exception as exc:
            log.error("langfuse_init_failed", error=str(exc))
    return _langfuse


def _mask_email(email: str) -> str:
    """Hash a customer email for user_id so raw PII is not stored."""
    if not email:
        return ""
    digest = hashlib.sha256(email.strip().lower().encode()).hexdigest()[:16]
    return f"cust_{digest}"


def start_trace(
    ticket_id: str,
    customer_email: str,
    channel: str,
) -> Optional[Any]:
    """Start a Langfuse trace for a ticket. Returns the v2 trace client."""
    lf = _get_langfuse()
    if not lf:
        return None
    try:
        trace = lf.trace(
            name="support_ticket",
            id=ticket_id,
            user_id=_mask_email(customer_email),
            session_id=ticket_id,
            tags=["support", channel],
            metadata={
                "ticket_id": ticket_id,
                "channel": channel,
            },
        )
        return trace
    except Exception as exc:
        log.warning("langfuse_trace_start_failed", error=str(exc))
        return None


def set_trace_input(trace, raw_message: str) -> None:
    """Set the trace input to the customer message (relevant, not arg dumps)."""
    if trace is None:
        return
    try:
        trace.update(input={"message": raw_message[:2000]})
    except Exception as exc:
        log.warning("langfuse_trace_input_failed", error=str(exc))


def start_agent_span(trace, agent_name: str, input_data: Optional[dict] = None) -> SpanContext:
    """Create a span under the trace and make it the active span.

    Returns a :class:`SpanContext`; call ``close(output)`` when the agent
    finishes. LLM calls made while the span is active are recorded as
    generations nested under it.
    """
    if trace is None:
        return SpanContext(None, None)
    try:
        span = trace.span(
            name=f"agent_{agent_name}",
            input=input_data,
            tags=["agent"],
        )
    except Exception as exc:
        log.warning("langfuse_span_start_failed", agent=agent_name, error=str(exc))
        return SpanContext(None, None)
    token = _current_span.set(span)
    return SpanContext(span, token)


def record_llm_generation(
    model: str,
    provider: str,
    messages: list,
    output: str,
    usage: Optional[dict] = None,
) -> None:
    """Record an LLM call as a generation nested under the active agent span.

    ``messages`` is a list of LangChain base messages.
    """
    span = _current_span.get()
    if span is None:
        return
    try:
        span.generation(
            name=f"gen_{provider}",
            model=model or provider,
            input=[_message_dict(m) for m in messages],
            output=output,
            usage=usage,
            metadata={"provider": provider},
        )
    except Exception as exc:
        log.warning("langfuse_generation_failed", error=str(exc), model=model)


def record_decision_score(
    trace,
    decision: str,
    priority: str,
    processing_time_ms: int,
    human_approved: Optional[bool],
) -> None:
    """Record outcome metrics for the ticket."""
    if trace is None:
        return
    try:
        # Keep the decision string on the trace; scores stay numeric.
        trace.update(
            output={
                "decision": decision,
                "processing_time_ms": processing_time_ms,
                "human_approved": human_approved,
            }
        )
        trace.score(name="priority", value=_PRIORITY_SCORE.get(priority, 0.0))
        trace.score(name="auto_resolved", value=1.0 if decision == "auto_reply" else 0.0)
        if human_approved is not None:
            trace.score(
                name="human_approval",
                value=1.0 if human_approved else 0.0,
            )
    except Exception as exc:
        log.warning("langfuse_score_failed", error=str(exc))


def _message_dict(message) -> dict:
    """Serialise a LangChain message for the generation input."""
    return {"role": getattr(message, "type", "message"), "content": message.content}


def flush_traces() -> None:
    """Flush all pending traces — call on shutdown."""
    lf = _get_langfuse()
    if lf:
        try:
            lf.flush()
        except Exception:
            pass