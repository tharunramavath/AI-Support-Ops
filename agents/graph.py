"""
The support workflow.

  load_context → triage ─┬─ risky ─────────────────────────────→ finalize
                         └─ retrieve → resolve → verify ───────→ finalize
"""
from __future__ import annotations

import time
from functools import lru_cache

import structlog
from langgraph.graph import END, START, StateGraph

from agents import nodes
from agents.models import SupportState, new_ticket_id
from monitoring.tracer import set_trace_input, start_agent_span

_TRACE_KEY = "langfuse_trace_client"

log = structlog.get_logger(__name__)


def _traced(name: str, fn):
    """Time each node and record it as a Langfuse span."""

    def run(state: SupportState) -> dict:
        span = start_agent_span(
            state.get(_TRACE_KEY), name, input_data={"ticket_id": state.get("ticket_id")}
        )
        start = time.perf_counter()
        try:
            update = fn(state)
        except Exception:
            span.close()
            raise
        elapsed = round((time.perf_counter() - start) * 1000)
        if update.get("agent_logs"):
            update["agent_logs"][-1]["latency_ms"] = elapsed
        span.close(output=({"update": sorted(update)}, {"latency_ms": elapsed}))
        return update

    return run


@lru_cache(maxsize=1)
def get_graph():
    graph = StateGraph(SupportState)
    for name in ("load_context", "triage", "retrieve", "resolve", "verify", "finalize"):
        graph.add_node(name, _traced(name, getattr(nodes, name)))
    graph.add_edge(START, "load_context")
    graph.add_edge("load_context", "triage")
    graph.add_conditional_edges("triage", nodes.route_after_triage, ["retrieve", "finalize"])
    graph.add_edge("retrieve", "resolve")
    graph.add_edge("resolve", "verify")
    graph.add_edge("verify", "finalize")
    graph.add_edge("finalize", END)
    return graph.compile()


def run_support_workflow(
    raw_message: str,
    customer_email: str,
    customer_name: str = "",
    channel: str = "api",
    ticket_id: str | None = None,
    history: list[dict] | None = None,
    trace=None,
) -> SupportState:
    """Process one customer message and return the final state."""
    start = time.perf_counter()
    ticket_id = ticket_id or new_ticket_id()
    set_trace_input(trace, raw_message)
    initial: SupportState = {
        "ticket_id": ticket_id,
        "raw_message": raw_message,
        "history": history or [],
        "customer_email": customer_email,
        "customer_name": customer_name,
        "channel": channel,
        "agent_logs": [],
        "error": None,
        _TRACE_KEY: trace,
    }
    log.info("workflow_start", ticket_id=ticket_id, channel=channel)
    try:
        final = dict(get_graph().invoke(initial))
    except Exception as exc:
        log.error("workflow_failed", ticket_id=ticket_id, error=str(exc))
        final = {**initial, "status": "error", "error": str(exc)}
    final.pop(_TRACE_KEY, None)
    final["processing_time_ms"] = round((time.perf_counter() - start) * 1000)
    log.info("workflow_complete", ticket_id=ticket_id, status=final.get("status"),
             elapsed_ms=final["processing_time_ms"])
    return final
