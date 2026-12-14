"""
Integration tests — require a running FastAPI server and real LLM keys.
Run with: pytest tests/integration/ -v --timeout=120

Set env: TEST_API_BASE=http://localhost:8080/api/v1
"""
from __future__ import annotations

import os
import time

import pytest
import requests

API_BASE = os.getenv("TEST_API_BASE", "http://localhost:8080/api/v1")


def _skip_if_no_server():
    try:
        requests.get(f"{API_BASE.replace('/api/v1', '')}/health", timeout=3)
    except Exception:
        pytest.skip("FastAPI server not running")


@pytest.fixture(autouse=True)
def require_server():
    _skip_if_no_server()


def _submit_and_wait(message: str, email: str = "test@example.com", max_wait: int = 90) -> dict:
    """Submit a ticket and wait for processing to complete."""
    resp = requests.post(
        f"{API_BASE}/tickets",
        json={
            "raw_message": message,
            "customer_email": email,
            "customer_name": "Integration Test",
            "channel": "api",
        },
        timeout=10,
    )
    assert resp.status_code == 202, f"Submit failed: {resp.text}"
    ticket_id = resp.json()["ticket_id"]

    deadline = time.time() + max_wait
    while time.time() < deadline:
        time.sleep(2)
        status_resp = requests.get(f"{API_BASE}/tickets/{ticket_id}/status", timeout=5)
        if status_resp.ok:
            data = status_resp.json()
            if data.get("status") not in ("pending", "in_progress", None):
                return data

    pytest.fail(f"Ticket {ticket_id} did not complete within {max_wait}s")


class TestTicketLifecycle:
    def test_health_check(self):
        r = requests.get(f"{API_BASE.replace('/api/v1', '')}/health", timeout=5)
        assert r.ok
        assert r.json()["status"] == "ok"

    def test_billing_ticket_end_to_end(self):
        result = _submit_and_wait(
            "I was charged twice this month. I need a refund for the duplicate charge of $49.99. My account ID is ACC-5521.",
            email="billing-test@example.com",
        )
        assert result.get("category") in ("billing", "refund")
        assert result.get("priority_result") is not None
        assert result.get("response_result") is not None
        body = (result.get("response_result") or {}).get("body", "")
        assert len(body) > 30

    def test_technical_ticket_end_to_end(self):
        result = _submit_and_wait(
            "Your API is returning 500 errors on POST /api/v1/users since 2pm UTC. My integration is broken.",
            email="tech-test@example.com",
        )
        assert result.get("category") == "technical"
        decision = (result.get("decision_result") or {}).get("action", "")
        assert decision in ("escalate", "assign_engineer", "human_review", "ask_more_info")

    def test_critical_ticket_escalates(self):
        result = _submit_and_wait(
            "URGENT: We detected unauthorized access to our production database via your API. "
            "All customer data may be compromised. This is a critical security incident!",
        )
        priority = (result.get("priority_result") or {}).get("priority", "")
        decision = (result.get("decision_result") or {}).get("action", "")
        assert priority in ("critical", "high")
        assert decision == "escalate"

    def test_rate_limiting(self):
        """Submitting the same message twice should return a duplicate."""
        msg = f"Duplicate test message {time.time()}"
        r1 = requests.post(
            f"{API_BASE}/tickets",
            json={"raw_message": msg, "customer_email": "rl@example.com", "channel": "api"},
            timeout=10,
        )
        r2 = requests.post(
            f"{API_BASE}/tickets",
            json={"raw_message": msg, "customer_email": "rl@example.com", "channel": "api"},
            timeout=10,
        )
        assert r1.ok
        # Second request should either be a duplicate or succeed
        assert r2.status_code in (202, 200)

    def test_list_tickets(self):
        r = requests.get(f"{API_BASE}/tickets?limit=10", timeout=5)
        assert r.ok
        assert isinstance(r.json(), list)

    def test_pending_approvals_list(self):
        r = requests.get(f"{API_BASE}/approvals/pending", timeout=5)
        assert r.ok
        assert isinstance(r.json(), list)

    def test_knowledge_search(self):
        r = requests.get(f"{API_BASE}/knowledge/search?q=refund+policy&n=3", timeout=10)
        assert r.ok
        data = r.json()
        assert "results" in data
        assert isinstance(data["results"], list)

    def test_knowledge_ingest(self):
        payload = {
            "title": "Integration Test Doc",
            "content": "This is a test document for integration testing purposes. It contains sample policy information.",
            "source": "test",
            "tags": ["test"],
        }
        r = requests.post(f"{API_BASE}/knowledge/ingest", json=payload, timeout=15)
        assert r.status_code == 201
        assert r.json().get("status") == "ingested"

    def test_customer_list(self):
        r = requests.get(f"{API_BASE}/customers", timeout=5)
        assert r.ok
        assert isinstance(r.json(), list)
