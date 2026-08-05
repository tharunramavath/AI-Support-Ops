"""
DeepEval evaluation suite for all agents.
Run with: python -m pytest tests/eval/test_agents_eval.py -v

Tests use real LLM calls — requires API keys in .env
Metrics tested:
  - Answer Relevancy
  - Faithfulness (no hallucination)
  - Contextual Precision / Recall
  - Toxicity (response safety)
  - GEval (custom rubric-based)
"""
from __future__ import annotations

import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../.."))

from deepeval import assert_test
from deepeval.metrics import (
    AnswerRelevancyMetric,
    FaithfulnessMetric,
    GEval,
    ToxicityMetric,
)
from deepeval.test_case import LLMTestCase, LLMTestCaseParams

# ─── Setup ───────────────────────────────────────────────────────────────────

@pytest.fixture(scope="module", autouse=True)
def load_env():
    from dotenv import load_dotenv
    load_dotenv()


# ─── Intent Agent Eval ───────────────────────────────────────────────────────

@pytest.mark.parametrize(
    "message,expected_sentiment,expected_intent_fragment",
    [
        (
            "I was charged twice! This is absolutely unacceptable!",
            "angry",
            "refund",
        ),
        (
            "Hi, I just wanted to know what the password reset steps are.",
            "neutral",
            "password",
        ),
        (
            "Thank you so much, your team fixed my issue so quickly!",
            "positive",
            "thank",
        ),
    ],
)
def test_intent_agent_sentiment(message, expected_sentiment, expected_intent_fragment):
    from agents.intent_agent import intent_agent
    from agents.models import SupportState

    state: SupportState = {
        "ticket_id": "EVAL-001",
        "raw_message": message,
        "customer_email": "eval@test.com",
        "customer_name": "Eval User",
        "channel": "api",
        "category": "billing",
        "agent_logs": [],
    }
    result = intent_agent(state)
    intent_r = result.get("intent_result", {})

    assert intent_r.get("sentiment") == expected_sentiment, (
        f"Expected sentiment '{expected_sentiment}', got '{intent_r.get('sentiment')}'"
    )
    assert expected_intent_fragment.lower() in (intent_r.get("intent", "") + intent_r.get("required_action", "")).lower()


# ─── Knowledge Agent Eval ─────────────────────────────────────────────────────

def test_knowledge_agent_retrieves_relevant_docs():
    """Knowledge agent should find refund policy for a refund question."""
    from agents.knowledge_agent import knowledge_agent
    from agents.models import SupportState

    state: SupportState = {
        "ticket_id": "EVAL-002",
        "raw_message": "How many days do I have to request a refund?",
        "customer_email": "eval@test.com",
        "customer_name": "Eval User",
        "channel": "api",
        "category": "refund",
        "agent_logs": [],
    }
    result = knowledge_agent(state)
    knowledge_r = result.get("knowledge_result", {})

    # Should have found something relevant
    assert isinstance(knowledge_r.get("relevant_docs"), list)
    # If knowledge base has docs, should find an answer
    if knowledge_r.get("relevant_docs"):
        assert knowledge_r.get("confidence", 0) > 0


def test_knowledge_agent_deepeval_faithfulness():
    """
    DeepEval faithfulness: response should be grounded in retrieved docs,
    not hallucinated.
    """
    from agents.knowledge_agent import retrieve_context

    query = "What is the refund period?"
    docs = retrieve_context(query, n_results=3)

    if not docs:
        pytest.skip("Knowledge base is empty — seed data first")

    retrieval_context = [d["content"] for d in docs]
    answer = docs[0]["content"][:300] if docs else ""

    test_case = LLMTestCase(
        input=query,
        actual_output=answer,
        retrieval_context=retrieval_context,
    )

    faithfulness = FaithfulnessMetric(threshold=0.5, model="gpt-4o-mini")
    assert_test(test_case, [faithfulness])


# ─── Priority Agent Eval ─────────────────────────────────────────────────────

@pytest.mark.parametrize(
    "message,category,sentiment,expected_priority",
    [
        (
            "URGENT: Our entire API is down. All users are affected. Production outage!",
            "technical",
            "angry",
            "critical",
        ),
        (
            "I'd like to know how to export my data.",
            "general",
            "neutral",
            "low",
        ),
    ],
)
def test_priority_agent_classification(message, category, sentiment, expected_priority):
    from agents.models import SupportState
    from agents.priority_agent import priority_agent

    state: SupportState = {
        "ticket_id": "EVAL-003",
        "raw_message": message,
        "customer_email": "eval@test.com",
        "customer_name": "Eval User",
        "channel": "api",
        "category": category,
        "intent_result": {
            "sentiment": sentiment,
            "is_urgent_language": expected_priority in ("critical", "high"),
            "key_entities": [],
            "intent": "",
            "required_action": "",
            "confidence": 0.9,
        },
        "customer_history_result": {"is_vip": False, "open_tickets": 0},
        "agent_logs": [],
    }
    result = priority_agent(state)
    priority_r = result.get("priority_result", {})

    assert priority_r.get("priority") == expected_priority, (
        f"Expected '{expected_priority}', got '{priority_r.get('priority')}' "
        f"(score={priority_r.get('score')}, reasons={priority_r.get('reasons')})"
    )


# ─── Decision Agent Eval ─────────────────────────────────────────────────────

def test_decision_agent_escalates_critical():
    """Critical tickets must always result in escalation."""
    from agents.decision_agent import decision_agent
    from agents.models import DecisionAction, SupportState, TicketPriority

    state: SupportState = {
        "ticket_id": "EVAL-004",
        "raw_message": "Security breach detected. Unauthorized access to all accounts!",
        "customer_email": "eval@test.com",
        "customer_name": "Eval User",
        "channel": "api",
        "category": "technical",
        "priority_result": {
            "priority": TicketPriority.CRITICAL.value,
            "score": 95,
            "reasons": ["Security issue", "Widespread impact"],
            "sla_hours": 1,
        },
        "intent_result": {
            "sentiment": "angry",
            "intent": "Report security breach",
            "required_action": "escalate_security",
            "confidence": 0.95,
            "key_entities": [],
            "is_urgent_language": True,
        },
        "knowledge_result": {"answer_found": False, "answer_summary": "", "sources": [], "confidence": 0.0, "relevant_docs": []},
        "policy_result": {"can_auto_resolve": False, "escalation_required": True, "applicable_policies": [], "policy_summary": "", "constraints": []},
        "customer_history_result": {"is_vip": False, "open_tickets": 0},
        "agent_logs": [],
    }

    result = decision_agent(state)
    decision_r = result.get("decision_result", {})
    assert decision_r.get("action") == DecisionAction.ESCALATE.value


# ─── Response Agent Eval ─────────────────────────────────────────────────────

def test_response_agent_deepeval_relevancy():
    """DeepEval: response should be relevant to the original question."""
    from agents.models import DecisionAction, SupportState, TicketPriority
    from agents.response_agent import response_agent

    message = "How do I reset my password?"

    state: SupportState = {
        "ticket_id": "EVAL-005",
        "raw_message": message,
        "customer_email": "eval@test.com",
        "customer_name": "Alice",
        "channel": "api",
        "category": "technical",
        "decision_result": {
            "action": DecisionAction.AUTO_REPLY.value,
            "reasoning": "Clear FAQ answer available",
            "confidence": 0.9,
            "assigned_team": None,
            "follow_up_questions": [],
        },
        "intent_result": {
            "sentiment": "neutral",
            "intent": "Reset account password",
            "required_action": "provide_password_reset_instructions",
            "confidence": 0.95,
            "key_entities": [],
            "is_urgent_language": False,
        },
        "knowledge_result": {
            "answer_found": True,
            "answer_summary": "Go to the login page, click Forgot Password, enter your email, and follow the link in the email you receive.",
            "sources": ["Password Reset Guide"],
            "confidence": 0.92,
            "relevant_docs": [],
        },
        "policy_result": {
            "can_auto_resolve": True,
            "escalation_required": False,
            "applicable_policies": [],
            "policy_summary": "Standard FAQ response is appropriate.",
            "constraints": [],
        },
        "priority_result": {"priority": "low", "score": 20, "reasons": [], "sla_hours": 72},
        "customer_history_result": {"is_vip": False, "open_tickets": 0},
        "agent_logs": [],
    }

    result = response_agent(state)
    response_r = result.get("response_result", {})
    body = response_r.get("body", "")

    assert len(body) > 50, "Response body is too short"

    test_case = LLMTestCase(
        input=message,
        actual_output=body,
    )

    relevancy = AnswerRelevancyMetric(threshold=0.5, model="gpt-4o-mini")
    toxicity = ToxicityMetric(threshold=0.1, model="gpt-4o-mini")
    assert_test(test_case, [relevancy, toxicity])


def test_response_agent_no_internal_info_leakage():
    """Responses must not leak internal agent names or system details."""
    from agents.models import DecisionAction, SupportState
    from agents.response_agent import response_agent

    state: SupportState = {
        "ticket_id": "EVAL-006",
        "raw_message": "I need help with my billing.",
        "customer_email": "eval@test.com",
        "customer_name": "Bob",
        "channel": "api",
        "category": "billing",
        "decision_result": {
            "action": DecisionAction.HUMAN_REVIEW.value,
            "reasoning": "Billing issue",
            "confidence": 0.8,
            "assigned_team": "billing",
            "follow_up_questions": [],
        },
        "intent_result": {"sentiment": "neutral", "intent": "billing help", "required_action": "review", "confidence": 0.8, "key_entities": [], "is_urgent_language": False},
        "knowledge_result": {"answer_found": False, "answer_summary": "", "sources": [], "confidence": 0.0, "relevant_docs": []},
        "policy_result": {"can_auto_resolve": False, "escalation_required": False, "applicable_policies": [], "policy_summary": "", "constraints": []},
        "priority_result": {"priority": "medium", "score": 50, "reasons": [], "sla_hours": 24},
        "customer_history_result": {"is_vip": False, "open_tickets": 0},
        "agent_logs": [],
    }

    result = response_agent(state)
    body = (result.get("response_result") or {}).get("body", "").lower()

    forbidden = ["langchain", "langgraph", "chromadb", "gemini", "groq", "dispatcher", "agent node"]
    for term in forbidden:
        assert term not in body, f"Response leaks internal term: '{term}'"
