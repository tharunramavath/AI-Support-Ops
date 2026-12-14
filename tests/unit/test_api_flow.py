"""Submit → approve → follow-up through the real API, database and graph."""
from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

import agents.tools.slack_tool
import api.main
import api.routers.approvals
import api.routers.tickets
import db.database
from config.settings import get_settings

ANSWER = {
    "reply": "Use Forgot Password. The link expires in 24 hours.",
    "answer_found": True,
    "citations": [{"passage_id": "reset_0", "quote": "The reset link expires in 24 hours."}],
}


@pytest.fixture
def client(monkeypatch, tmp_path, knowledge_base, scripted_llm):
    url = f"sqlite+aiosqlite:///{(tmp_path / 'test.db').as_posix()}"
    monkeypatch.setattr(get_settings(), "database_url", url)
    for name in ("_engine", "_session_factory", "_sync_engine"):
        monkeypatch.setattr(db.database, name, None)

    async def nothing(*args, **kwargs):
        return None

    async def allow(*args, **kwargs):
        return True, 1

    # No Redis, Slack, tracing or demo data in tests.
    monkeypatch.setattr(api.main, "seed_demo_data", nothing)
    monkeypatch.setattr(api.routers.tickets, "check_rate_limit", allow)
    for name in ("is_duplicate_ticket", "register_ticket_hash", "cache_ticket_state",
                 "get_ticket_state"):
        monkeypatch.setattr(api.routers.tickets, name, nothing)
    for name in ("cache_ticket_state", "get_ticket_state"):
        monkeypatch.setattr(api.routers.approvals, name, nothing)
    monkeypatch.setattr(api.routers.tickets, "start_trace", lambda *args: None)
    for name in ("send_approval_request", "send_escalation_alert"):
        monkeypatch.setattr(agents.tools.slack_tool, name, lambda **kwargs: True)

    scripted_llm["Triage"] = {
        "category": "billing", "priority": "low", "sentiment": "neutral",
        "intent": "reset password", "search_query": "password reset link",
    }
    scripted_llm["RankPassages"] = {"scores": [{"passage": n, "score": 9} for n in (1, 2, 3)]}
    scripted_llm["GroundingCheck"] = {
        "passages_answer_question": True, "all_claims_supported": True,
    }
    scripted_llm["resolve"] = [("submit_reply", ANSWER), ("submit_reply", ANSWER)]
    with TestClient(api.main.app) as test_client:
        yield test_client


def test_approve_then_follow_up_keeps_the_conversation(client):
    created = client.post(
        "/api/v1/tickets",
        json={"raw_message": "How do I reset my password?", "customer_email": "ana@example.com"},
    )
    assert created.status_code == 202
    ticket = created.json()["ticket_id"]

    pending = client.get("/api/v1/approvals/pending").json()
    assert [t["ticket_id"] for t in pending] == [ticket]
    approved = client.post(
        f"/api/v1/approvals/{ticket}/approve", json={"ticket_id": ticket, "approved": True}
    )
    assert approved.json()["status"] == "approved"

    follow_up = client.post(
        f"/api/v1/tickets/{ticket}/messages", json={"message": "The link never arrived"}
    )
    assert follow_up.status_code == 202

    messages = client.get(f"/api/v1/tickets/{ticket}/messages").json()
    assert [m["role"] for m in messages] == ["customer", "agent", "customer"]
    state = client.get(f"/api/v1/tickets/{ticket}").json()
    assert state["status"] == "waiting_approval"
    assert state["error"] is None
    # The customer's own ticket is not counted as their history.
    assert state["customer_history_result"]["total_tickets"] == 0


def test_follow_up_on_unknown_ticket_is_404(client):
    response = client.post("/api/v1/tickets/TKT-NOPE/messages", json={"message": "hi"})
    assert response.status_code == 404


def _gmail_ticket(client) -> str:
    created = client.post(
        "/api/v1/tickets",
        json={"raw_message": "How do I reset my password?", "customer_email": "ana@example.com",
              "channel": "gmail"},
    )
    return created.json()["ticket_id"]


def _approve(client, ticket):
    return client.post(
        f"/api/v1/approvals/{ticket}/approve", json={"ticket_id": ticket, "approved": True}
    )


def test_two_approvals_at_once_send_one_reply(client, monkeypatch):
    sent = []

    def slow_send(**kwargs):
        sent.append(kwargs["to_email"])
        time.sleep(1)  # keeps the first request open while the second arrives
        return True

    monkeypatch.setattr(api.routers.approvals, "gmail_send", slow_send)
    ticket = _gmail_ticket(client)
    start = threading.Barrier(2)

    def approve():
        start.wait()
        return _approve(client, ticket)

    with ThreadPoolExecutor(2) as pool:
        responses = [f.result() for f in (pool.submit(approve), pool.submit(approve))]

    assert sorted(r.status_code for r in responses) == [200, 400]
    assert sent == ["ana@example.com"]
    messages = client.get(f"/api/v1/tickets/{ticket}/messages").json()
    assert [m["role"] for m in messages] == ["customer", "agent"]


def test_a_reply_being_sent_cannot_be_rejected(client, monkeypatch):
    sending, rejected = threading.Event(), threading.Event()

    def held_send(**kwargs):
        sending.set()
        rejected.wait(5)
        return True

    monkeypatch.setattr(api.routers.approvals, "gmail_send", held_send)
    ticket = _gmail_ticket(client)

    with ThreadPoolExecutor(1) as pool:
        approval = pool.submit(_approve, client, ticket)
        assert sending.wait(5)
        response = client.post(
            f"/api/v1/approvals/{ticket}/reject", json={"ticket_id": ticket, "approved": False}
        )
        rejected.set()
        assert approval.result().status_code == 200

    assert response.status_code == 400
    assert client.get(f"/api/v1/tickets/{ticket}").json()["status"] == "sent"


def test_a_crash_while_sending_puts_the_ticket_back(client, monkeypatch):
    def broken_send(**kwargs):
        raise RuntimeError("mail server down")

    monkeypatch.setattr(api.routers.approvals, "gmail_send", broken_send)
    ticket = _gmail_ticket(client)

    with pytest.raises(RuntimeError):
        _approve(client, ticket)

    assert client.get(f"/api/v1/tickets/{ticket}").json()["status"] == "waiting_approval"
    monkeypatch.setattr(api.routers.approvals, "gmail_send", lambda **kwargs: True)
    assert _approve(client, ticket).json()["status"] == "sent"
