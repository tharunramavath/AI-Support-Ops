from __future__ import annotations

import pytest

from agents import citations, policy
from agents.models import DecisionAction

PASSAGES = [{"id": "p1", "content": "Full refunds are available within **30 days** of purchase."}]
GOOD = [{"passage_id": "p1", "quote": "within 30 days of purchase"}]


def test_verified_reply():
    assert citations.verify("You have 30 days.", GOOD, PASSAGES, []) == []


@pytest.mark.parametrize(
    "reply,cites,expected",
    [
        ("Yes.", [], "no citations"),
        ("Yes.", [{"passage_id": "nope", "quote": "within 30 days"}], "unknown passage"),
        ("Yes.", [{"passage_id": "p1", "quote": "within 90 days of purchase"}], "quote not found"),
        ("You have 45 days.", GOOD, "unsupported numbers: 45"),
    ],
)
def test_unverified_replies(reply, cites, expected):
    assert any(expected in p for p in citations.verify(reply, cites, PASSAGES, []))


def test_numbers_from_the_customer_are_allowed():
    assert citations.verify("About your $12 charge.", GOOD, PASSAGES, ["I paid $12"]) == []


def _safe(**overrides):
    state = {
        "category": "technical",
        "triage": {"risk_flags": [], "requested_actions": []},
        "priority_result": {"priority": "low"},
        "knowledge_result": {
            "answer_found": True, "confidence": 0.9, "citations_verified": True, "grounded": True,
        },
        "draft": {"missing_information": []},
        "agent_logs": [],
    }
    state.update(overrides)
    return state


def test_auto_reply_when_every_check_passes():
    assert policy.decide(_safe())[0] == DecisionAction.AUTO_REPLY


@pytest.mark.parametrize(
    "overrides",
    [
        {"category": "refund"},
        {"priority_result": {"priority": "high"}},
        {"priority_result": {}},
        {"knowledge_result": {"answer_found": False}},
        {"knowledge_result": {"answer_found": True, "confidence": 0.6, "citations_verified": True}},
        {"knowledge_result": {"answer_found": True, "confidence": 0.9, "citations_verified": False}},
        {"knowledge_result": {"answer_found": True, "confidence": 0.9,
                              "citations_verified": True, "grounded": False}},
        {"triage": {"requested_actions": ["account_deletion"]}},
        {"triage": {"requested_actions": ["security_reset"]}},
        {"agent_logs": [{"agent": "triage", "error": "429"}]},
    ],
)
def test_auto_reply_blocked(overrides):
    assert policy.decide(_safe(**overrides))[0] == DecisionAction.HUMAN_REVIEW


def test_unreadable_policy_file_blocks_auto_reply(monkeypatch, tmp_path):
    monkeypatch.setattr(policy, "POLICY_FILE", tmp_path / "missing.yaml")
    policy.load_policies.cache_clear()
    try:
        assert policy.decide(_safe())[0] == DecisionAction.HUMAN_REVIEW
    finally:
        policy.load_policies.cache_clear()


def test_risk_flag_backstop_does_not_depend_on_the_model():
    assert "legal_threat" in policy.detect_risk_flags("My lawyer will be in touch", [])
    assert policy.detect_risk_flags("How do I reset my password?", []) == []


def test_priority_floors():
    assert policy.score_priority("low", "billing", "neutral", False, [])[0] == "medium"
    assert policy.score_priority("low", "general", "angry", False, [])[0] == "high"
    assert policy.score_priority("low", "general", "neutral", False, ["data_breach"])[0] == "critical"


def test_refund_windows_differ_for_vip():
    assert "full refund" in policy.refund_eligibility(45, is_vip=True)
    assert "50% refund" in policy.refund_eligibility(45, is_vip=False)
