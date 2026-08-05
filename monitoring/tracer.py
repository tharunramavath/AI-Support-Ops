"""
Langfuse monitoring integration.
Wraps ticket processing with traces for:
- Full workflow latency
- Per-agent latency
- LLM calls (model, tokens, cost)
- Decision outcomes
- Evaluation scores
"""
from __future__ import annotations

from typing import Any, Optional

import structlog

from config.settings import get_settings

log = structlog.get_logger(__name__)

_langfuse = None

# Numeric mapping so Langfuse scores stay numeric (strings are rejected).
_PRIORITY_SCORE = {"critical": 4.0, "high": 3.0, "medium": 2.0, "low": 1.0}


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


def start_trace(ticket_id: str, customer_email: str, channel: str) -> Optional[Any]:
    """Start a Langfuse trace for a ticket."""
    lf = _get_langfuse()
    if not lf:
        return None
    try:
        trace = lf.trace(
            name="support_ticket",
            id=ticket_id,
            metadata={
                "ticket_id": ticket_id,
                "customer_email": customer_email,
                "channel": channel,
            },
            tags=["support", channel],
        )
        return trace
    except Exception as exc:
        log.warning("langfuse_trace_start_failed", error=str(exc))
        return None


def record_agent_span(
    trace,
    agent_name: str,
    input_data: dict,
    output_data: dict,
    latency_ms: int,
) -> None:
    """Record a span for an individual agent run."""
    if trace is None:
        return
    try:
        trace.span(
            name=f"agent_{agent_name}",
            input=input_data,
            output=output_data,
            metadata={"latency_ms": latency_ms},
        )
    except Exception as exc:
        log.warning("langfuse_span_failed", agent=agent_name, error=str(exc))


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
        trace.update(metadata={"decision": decision, "processing_time_ms": processing_time_ms})
        trace.score(name="priority", value=_PRIORITY_SCORE.get(priority, 0.0))
        trace.score(name="auto_resolved", value=1.0 if decision == "auto_reply" else 0.0)
        if human_approved is not None:
            trace.score(
                name="human_approval",
                value=1.0 if human_approved else 0.0,
            )
    except Exception as exc:
        log.warning("langfuse_score_failed", error=str(exc))


def flush_traces() -> None:
    """Flush all pending traces — call on shutdown."""
    lf = _get_langfuse()
    if lf:
        try:
            lf.flush()
        except Exception:
            pass
