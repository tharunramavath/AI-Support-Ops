"""
Regression tests for the LangGraph workflow definition.

Verifies the parallel specialist fan-out respects cross-agent data
dependencies (priority needs intent + customer history; policy needs
intent + priority + customer history).
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../.."))


def test_parallel_specialists_respects_dependencies(monkeypatch):
    """priority/policy must observe outputs produced in earlier waves."""
    import agents.graph as g

    observed: dict[str, dict] = {}

    def make(agent_name, reads, writes_key, value):
        def fake(state):
            observed[agent_name] = {k: state.get(k) for k in reads}
            result = dict(state)
            result[writes_key] = value
            result["agent_logs"] = state.get("agent_logs", []) + [
                {"agent": agent_name}
            ]
            return result

        fake.__name__ = agent_name
        return fake

    monkeypatch.setattr(
        g,
        "intent_agent",
        make("intent", [], "intent_result", {"intent": "refund", "confidence": 0.9}),
    )
    monkeypatch.setattr(
        g,
        "knowledge_agent",
        make("knowledge", [], "knowledge_result", {"answer_found": True}),
    )
    monkeypatch.setattr(
        g,
        "customer_history_agent",
        make(
            "customer_history",
            [],
            "customer_history_result",
            {"is_vip": True, "open_tickets": 2},
        ),
    )
    monkeypatch.setattr(
        g,
        "priority_agent",
        make(
            "priority",
            ["intent_result", "customer_history_result"],
            "priority_result",
            {"priority": "high"},
        ),
    )
    monkeypatch.setattr(
        g,
        "policy_agent",
        make(
            "policy",
            ["intent_result", "priority_result", "customer_history_result"],
            "policy_result",
            {"can_auto_resolve": True},
        ),
    )

    state = {
        "ticket_id": "TKT-TEST01",
        "raw_message": "Need help",
        "customer_email": "a@b.com",
        "category": "billing",
        "agent_logs": [],
    }

    merged = g.parallel_specialists(state)

    assert merged["intent_result"]["intent"] == "refund"
    assert merged["customer_history_result"]["is_vip"] is True
    assert merged["priority_result"]["priority"] == "high"
    assert merged["policy_result"]["can_auto_resolve"] is True

    # priority_agent must have seen the outputs it depends on.
    assert observed["priority"]["intent_result"]["intent"] == "refund"
    assert observed["priority"]["customer_history_result"]["is_vip"] is True

    # policy_agent must have seen the outputs it depends on.
    assert observed["policy"]["intent_result"]["intent"] == "refund"
    assert observed["policy"]["priority_result"]["priority"] == "high"
    assert observed["policy"]["customer_history_result"]["is_vip"] is True
