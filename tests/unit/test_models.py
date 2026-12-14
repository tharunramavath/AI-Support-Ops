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
