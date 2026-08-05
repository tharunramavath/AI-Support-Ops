"""
Unit tests — no LLM calls, no network.
Tests data models, state management, utility functions.
"""
from __future__ import annotations

import json
import sys
import os

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../.."))


# ─── Model Tests ─────────────────────────────────────────────────────────────

def test_ticket_id_format():
    from agents.models import new_ticket_id
    tid = new_ticket_id()
    assert tid.startswith("TKT-")
    assert len(tid) == 12  # TKT- + 8 hex chars


def test_inbound_ticket_validation():
    from agents.models import ChannelSource, InboundTicket
    t = InboundTicket(
        raw_message="Hello support",
        customer_email="test@example.com",
        customer_name="Test User",
        channel=ChannelSource.API,
    )
    assert t.customer_email == "test@example.com"
    assert t.channel == ChannelSource.API


def test_inbound_ticket_empty_message_rejected():
    from pydantic import ValidationError
    from agents.models import InboundTicket
    with pytest.raises(ValidationError):
        InboundTicket(raw_message="", customer_email="x@y.com")


def test_priority_result_sla():
    from agents.models import PriorityResult, TicketPriority
    r = PriorityResult(priority=TicketPriority.CRITICAL, score=90, sla_hours=1)
    assert r.sla_hours == 1
    assert r.priority == TicketPriority.CRITICAL


def test_decision_result_model():
    from agents.models import DecisionAction, DecisionResult
    r = DecisionResult(
        action=DecisionAction.ESCALATE,
        reasoning="Test",
        confidence=0.9,
        assigned_team="engineering",
    )
    assert r.action == DecisionAction.ESCALATE
    assert r.confidence == 0.9


def test_intent_result_model():
    from agents.models import IntentResult, Sentiment
    r = IntentResult(
        intent="refund request",
        sentiment=Sentiment.ANGRY,
        required_action="process_refund",
        confidence=0.95,
        key_entities=["ORD-123"],
        is_urgent_language=True,
    )
    assert r.sentiment == Sentiment.ANGRY
    assert "ORD-123" in r.key_entities


def test_support_state_is_typeddict():
    from agents.models import SupportState
    state: SupportState = {
        "ticket_id": "TKT-ABCD1234",
        "raw_message": "Test message",
        "customer_email": "a@b.com",
        "agent_logs": [],
        "status": "pending",
    }
    assert state["ticket_id"] == "TKT-ABCD1234"
    assert isinstance(state["agent_logs"], list)


# ─── Cache Utility Tests ──────────────────────────────────────────────────────

def test_make_serialisable():
    from db.cache import _make_serialisable
    from agents.models import TicketPriority
    from datetime import datetime

    data = {
        "priority": TicketPriority.HIGH,
        "created": datetime(2024, 1, 1, 12, 0, 0),
        "nested": {"a": [1, 2, 3]},
    }
    result = _make_serialisable(data)
    # Should be JSON-serialisable now
    serialised = json.dumps(result)
    parsed = json.loads(serialised)
    assert parsed["priority"] == "high"
    assert parsed["created"] == "2024-01-01T12:00:00"


# ─── Knowledge Agent Chunking ─────────────────────────────────────────────────

def test_document_chunking_logic():
    """Verify chunking produces multiple chunks for long content."""
    content = "A" * 2000  # 2000 chars > 800 chunk size
    chunk_size = 800
    overlap = 100
    chunks = []
    for i in range(0, len(content), chunk_size - overlap):
        chunk = content[i: i + chunk_size]
        if chunk.strip():
            chunks.append(chunk)
    assert len(chunks) >= 3


# ─── Settings Tests ────────────────────────────────────────────────────────────

def test_settings_allowed_origins_list():
    import os
    os.environ["GEMINI_API_KEY"] = "fake-key"
    os.environ["LLM_PROVIDER"] = "gemini"
    from config.settings import Settings
    s = Settings(
        gemini_api_key="fake",
        allowed_origins="http://localhost:8501,http://localhost:3000",
    )
    origins = s.allowed_origins_list
    assert "http://localhost:8501" in origins
    assert "http://localhost:3000" in origins


def test_settings_sla_defaults():
    from config.settings import Settings
    s = Settings(gemini_api_key="fake")
    assert s.company_sla_hours_critical == 1
    assert s.company_sla_hours_high == 4
    assert s.company_sla_hours_medium == 24
    assert s.company_sla_hours_low == 72


# ─── Dispatcher Prompt Formatting ────────────────────────────────────────────

def test_dispatcher_prompt_formats_correctly():
    from agents.prompts.system_prompts import DISPATCHER_SYSTEM, DISPATCHER_HUMAN
    system = DISPATCHER_SYSTEM.format(company_name="TestCorp")
    assert "TestCorp" in system

    human = DISPATCHER_HUMAN.format(
        customer_email="x@y.com",
        message="Hello support"
    )
    assert "x@y.com" in human
    assert "Hello support" in human


# ─── Response Agent Tone Selection ───────────────────────────────────────────

def test_response_tone_angry_is_empathetic():
    from agents.response_agent import _pick_tone
    assert _pick_tone("angry", "medium") == "empathetic"


def test_response_tone_positive_is_friendly():
    from agents.response_agent import _pick_tone
    assert _pick_tone("positive", "low") == "friendly"


def test_response_tone_critical_is_professional():
    from agents.response_agent import _pick_tone
    assert _pick_tone("neutral", "critical") == "professional"


# ─── Decision Agent Team Inference ───────────────────────────────────────────

def test_infer_team_billing():
    from agents.decision_agent import _infer_team
    assert _infer_team("billing") == "billing"
    assert _infer_team("refund") == "billing"


def test_infer_team_technical():
    from agents.decision_agent import _infer_team
    assert _infer_team("technical") == "engineering"


def test_infer_team_unknown():
    from agents.decision_agent import _infer_team
    assert _infer_team("foobar") == "support"
