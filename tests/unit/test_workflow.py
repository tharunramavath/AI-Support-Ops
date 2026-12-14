"""The whole graph, with a scripted model and an in-memory knowledge base."""
from __future__ import annotations

import pytest

import agents.nodes
from agents.graph import run_support_workflow

QUOTE = "The reset link expires in 24 hours."
TRIAGE = {
    "category": "technical", "priority": "low", "sentiment": "neutral",
    "intent": "reset password", "search_query": "password reset link",
}
REPLY = {
    "reply": "Use Forgot Password. The link expires in 24 hours.",
    "answer_found": True,
    "citations": [{"passage_id": "reset_0", "quote": QUOTE}],
}


@pytest.fixture(autouse=True)
def no_database(monkeypatch):
    monkeypatch.setattr(
        agents.nodes,
        "fetch_customer_data_sync",
        lambda email, exclude_ticket_id=None: {
            "customer_id": "1", "is_vip": False, "total_tickets": 0, "open_tickets": 0,
            "previous_issues": [], "subscription_tier": "pro", "lifetime_value": None,
        },
    )


@pytest.fixture
def script(knowledge_base, scripted_llm):
    scripted_llm["Triage"] = dict(TRIAGE)
    scripted_llm["RankPassages"] = {"scores": [{"passage": n, "score": 9} for n in (1, 2, 3)]}
    scripted_llm["resolve"] = [("submit_reply", REPLY)]
    scripted_llm["GroundingCheck"] = {
        "passages_answer_question": True, "all_claims_supported": True,
    }
    return scripted_llm


def _run(message="How do I reset my password?", **kwargs):
    return run_support_workflow(message, "a@example.com", "Ana", **kwargs)


def _steps(state):
    return [entry["agent"] for entry in state["agent_logs"]]


def test_cited_answer_is_auto_replied(script):
    state = _run()
    assert state["decision_result"]["action"] == "auto_reply"
    assert state["status"] == "approved"
    assert state["knowledge_result"]["citations_verified"] is True
    assert _steps(state) == ["context", "triage", "retrieval", "resolution", "verification",
                             "decision"]


def test_invented_number_goes_to_review(script):
    script["resolve"] = [("submit_reply", {**REPLY, "reply": "It expires in 48 hours."})]
    state = _run()
    assert state["decision_result"]["action"] == "human_review"
    assert state["status"] == "waiting_approval"


def test_on_topic_but_unanswered_goes_to_review(script):
    script["GroundingCheck"] = {"passages_answer_question": False, "all_claims_supported": True}
    state = _run()
    assert state["knowledge_result"]["citations_verified"] is True
    assert state["decision_result"]["action"] == "human_review"


def test_security_message_skips_drafting(script):
    state = _run("Someone hacked my account")
    assert state["status"] == "escalated"
    assert _steps(state) == ["context", "triage", "decision"]
    assert state["response_result"]["requires_human_approval"] is True


def test_agent_can_call_a_tool_before_replying(script):
    script["resolve"] = [
        ("check_refund_eligibility", {"days_since_purchase": 10}),
        ("submit_reply", {**REPLY, "missing_information": ["order number"]}),
    ]
    state = _run()
    assert state["decision_result"]["action"] == "ask_more_info"
    assert "order number" in state["response_result"]["body"]
    assert "full refund" in state["tool_outputs"][0]


def test_triage_failure_never_auto_replies(script, monkeypatch):
    del script["Triage"]
    state = _run()
    assert state["decision_result"]["action"] == "human_review"
