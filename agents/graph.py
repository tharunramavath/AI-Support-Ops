"""
LangGraph Workflow Definition
Builds the support operations state graph:

  dispatcher → [intent, knowledge, priority, customer_history, policy] → decision → response

The five specialist agents run as a fan-out (parallel) branch.
LangGraph's Send API is used for the parallel fan-out, then they converge
at the decision node.
"""
from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from typing import Any

import structlog
from langgraph.graph import END, StateGraph

from agents.customer_history_agent import customer_history_agent
from agents.decision_agent import decision_agent
from agents.dispatcher_agent import dispatcher_agent
from agents.intent_agent import intent_agent
from agents.knowledge_agent import knowledge_agent
from agents.models import SupportState, new_ticket_id
from agents.policy_agent import policy_agent
from agents.priority_agent import priority_agent
from agents.response_agent import response_agent
from monitoring.tracer import set_trace_input, start_agent_span

# Key under which the Langfuse trace object travels inside the state dict.
# It is set before graph.invoke() and popped before the state is returned so
# Redis/DB serialisation never touches the (non-JSON) Langfuse client.
_TRACE_KEY = "langfuse_trace_client"

log = structlog.get_logger(__name__)


# ─── Langfuse tracing ───────────────────────────────────────────────────────

# Maps an agent's state key to the human-readable span output.
_AGENT_OUTPUT_KEY = {
    "dispatcher_agent": "category",
    "intent_agent": "intent_result",
    "knowledge_agent": "knowledge_result",
    "priority_agent": "priority_result",
    "customer_history_agent": "customer_history_result",
    "policy_agent": "policy_result",
    "decision_agent": "decision_result",
    "response_agent": "response_result",
}


def _compact_input(state: SupportState) -> dict:
    """Relevant span input for an agent (user message + routing context)."""
    return {
        "message": state.get("raw_message", "")[:2000],
        "ticket_id": state.get("ticket_id"),
    }


def _traced(fn):
    """Wrap a graph node so its run becomes a Langfuse agent span."""
    name = fn.__name__

    def traced(state: SupportState) -> SupportState:
        span_ctx = start_agent_span(
            state.get(_TRACE_KEY), name, input_data=_compact_input(state)
        )
        start = time.perf_counter()
        try:
            result = fn(state)
        except Exception:
            span_ctx.close()
            raise
        elapsed_ms = int((time.perf_counter() - start) * 1000)
        out_key = _AGENT_OUTPUT_KEY.get(name)
        output = (
            {out_key: result.get(out_key)} if out_key and result.get(out_key) else None
        )
        span_ctx.close(output=(output, {"latency_ms": elapsed_ms}))
        return result

    return traced


# ─── Parallel specialist fan-out ─────────────────────────────────────────────

_MERGE_KEYS = (
    "intent_result",
    "knowledge_result",
    "priority_result",
    "customer_history_result",
    "policy_result",
    "agent_logs",
)


def _merge_result(merged: dict[str, Any], result: SupportState) -> None:
    """Merge the keys an agent set into the shared state dict."""
    for key in _MERGE_KEYS:
        value = result.get(key)
        if value is None:
            continue
        if key == "agent_logs":
            merged["agent_logs"] = merged.get("agent_logs", []) + [
                entry for entry in value if entry not in merged.get("agent_logs", [])
            ]
        else:
            merged[key] = value


def _run_batch(agents, state: SupportState, merged: dict[str, Any]) -> None:
    """Run a batch of agents concurrently and merge their outputs."""
    with ThreadPoolExecutor(max_workers=len(agents)) as pool:
        futures = {pool.submit(_traced(fn), state): fn.__name__ for fn in agents}
        for future in as_completed(futures):
            name = futures[future]
            try:
                _merge_result(merged, future.result())
            except Exception as exc:
                log.error("parallel_agent_failed", agent=name, error=str(exc))


def parallel_specialists(state: SupportState) -> SupportState:
    """
    Runs specialist agents in dependency-aware parallel waves.

    priority_agent and policy_agent read the outputs of intent_agent and
    customer_history_agent, so those producers must complete first. Each wave
    still fans out within the thread pool; the later waves receive the merged
    results of the earlier ones.
    """
    merged: dict[str, Any] = dict(state)

    # Wave 1 — producers (only depend on the dispatcher's category/output).
    _run_batch(
        [intent_agent, knowledge_agent, customer_history_agent],
        merged,
        merged,
    )
    # Wave 2 — depends on intent + customer history.
    _run_batch([priority_agent], merged, merged)
    # Wave 3 — depends on intent + priority + customer history.
    _run_batch([policy_agent], merged, merged)

    return merged


# ─── Graph construction ───────────────────────────────────────────────────────

def build_graph() -> StateGraph:
    graph = StateGraph(SupportState)

    graph.add_node("dispatcher", _traced(dispatcher_agent))
    graph.add_node("specialists", _traced(parallel_specialists))
    graph.add_node("decision", _traced(decision_agent))
    graph.add_node("response", _traced(response_agent))

    graph.set_entry_point("dispatcher")
    graph.add_edge("dispatcher", "specialists")
    graph.add_edge("specialists", "decision")
    graph.add_edge("decision", "response")
    graph.add_edge("response", END)

    return graph.compile()


# ─── Public entry point ───────────────────────────────────────────────────────

_compiled_graph = None


def get_graph():
    global _compiled_graph
    if _compiled_graph is None:
        _compiled_graph = build_graph()
    return _compiled_graph


def run_support_workflow(
    raw_message: str,
    customer_email: str,
    customer_name: str = "",
    channel: str = "api",
    attachments: list[str] | None = None,
    ticket_id: str | None = None,
    trace=None,
) -> SupportState:
    """
    Main entry point for processing a support ticket end-to-end.
    Returns the final state after all agents have run.
    """
    t0 = time.perf_counter()
    tid = ticket_id or new_ticket_id()
    set_trace_input(trace, raw_message)

    initial_state: SupportState = {
        "ticket_id": tid,
        "raw_message": raw_message,
        "customer_email": customer_email,
        "customer_name": customer_name,
        "channel": channel,
        "received_at": datetime.utcnow().isoformat(),
        "attachments": attachments or [],
        "agent_logs": [],
        "status": "in_progress",
        "error": None,
        "human_approved": None,
        "approval_notes": "",
        "final_sent": False,
        "langfuse_trace_id": None,
        _TRACE_KEY: trace,  # threaded to every node, including pool workers
    }

    log.info("workflow_start", ticket_id=tid, channel=channel, email=customer_email)

    try:
        graph = get_graph()
        final_state = graph.invoke(initial_state)
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        final_state["processing_time_ms"] = elapsed_ms
        log.info(
            "workflow_complete",
            ticket_id=tid,
            status=final_state.get("status"),
            elapsed_ms=elapsed_ms,
        )
        final_state.pop(_TRACE_KEY, None)
        return final_state
    except Exception as exc:
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        log.error("workflow_failed", ticket_id=tid, error=str(exc))
        return {
            **{k: v for k, v in initial_state.items() if k != _TRACE_KEY},
            "status": "error",
            "error": str(exc),
            "processing_time_ms": elapsed_ms,
        }
