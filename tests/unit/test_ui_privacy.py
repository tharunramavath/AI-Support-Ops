"""In the hosted demo, one visitor never sees what another typed."""
from __future__ import annotations

from pathlib import Path

import pytest
import requests
import streamlit as st
from streamlit.testing.v1 import AppTest

APP = str(Path(__file__).resolve().parents[2] / "ui" / "app.py")


class _Reply:
    ok = True

    def __init__(self, data):
        self.data = data

    def raise_for_status(self):
        pass

    def json(self):
        return self.data


@pytest.fixture
def api(monkeypatch):
    """A stand-in API that stores what the UI sends, like the real one."""
    tickets: list[dict] = []
    posts: list[str] = []

    def get(url, **kwargs):
        if url.endswith("/status"):
            ticket = next(t for t in tickets if t["ticket_id"] in url)
            return _Reply({**ticket, "status": "waiting_approval"})
        if url.endswith("/approvals/pending"):
            return _Reply([{**t, "draft_response": t["raw_message"]} for t in tickets])
        if url.endswith("/tickets"):
            return _Reply(tickets)
        if url.endswith("/customers"):
            return _Reply([{"email": t["customer_email"], "name": t["customer_name"]}
                           for t in tickets])
        return _Reply([])

    def post(url, json=None, **kwargs):
        posts.append(url)
        ticket_id = f"TKT-{len(tickets) + 1}"
        tickets.append({**json, "ticket_id": ticket_id, "status": "waiting_approval",
                        "category": "technical", "priority": "low"})
        return _Reply({"ticket_id": ticket_id})

    monkeypatch.setattr(requests, "get", get)
    monkeypatch.setattr(requests, "post", post)
    monkeypatch.setenv("API_BASE", "http://demo.test/api/v1")
    st.cache_data.clear()
    yield tickets, posts
    st.cache_data.clear()


def _visitor() -> AppTest:
    app = AppTest.from_file(APP, default_timeout=60).run()
    assert not app.exception
    return app


def _submit(app: AppTest, message: str) -> None:
    app.text_area(key="message").input(message)
    next(b for b in app.button if "Submit Ticket" in b.label).click().run()
    st.cache_data.clear()
    app.run()


def _screen(app: AppTest) -> str:
    """Everything a visitor could read on the page."""
    parts = [e.value for kind in (app.markdown, app.text_area, app.text_input) for e in kind]
    parts += [e.label for e in app.expander]
    parts += [e.value.to_string() for e in app.dataframe]
    return "\n".join(map(str, parts))


def test_a_visitor_sees_only_their_own_tickets(api, monkeypatch):
    monkeypatch.setenv("HOSTED_DEMO", "1")
    first, second = _visitor(), _visitor()

    _submit(first, "my secret is BLUEBIRD")
    second.run()

    assert "BLUEBIRD" in _screen(first)
    assert "BLUEBIRD" not in _screen(second)
    assert "TKT-1" not in _screen(second)


def test_the_stored_email_is_per_visitor_but_shown_as_typed(api, monkeypatch):
    monkeypatch.setenv("HOSTED_DEMO", "1")
    tickets, _ = api
    first, second = _visitor(), _visitor()

    _submit(first, "hello")
    _submit(second, "hello again")

    assert tickets[0]["customer_email"] != tickets[1]["customer_email"]
    assert "+v-" not in _screen(first)
    assert "test@example.com" in _screen(first)


def test_a_visitor_cannot_follow_up_on_another_ticket(api, monkeypatch):
    monkeypatch.setenv("HOSTED_DEMO", "1")
    _, posts = api
    first, second = _visitor(), _visitor()
    _submit(first, "mine")

    next(t for t in second.text_input if t.label == "Ticket ID").input("TKT-1")
    second.text_area(key="follow_up").input("let me in")
    next(b for b in second.button if b.label == "Send follow-up").click().run()

    assert not [url for url in posts if url.endswith("/messages")]
    assert any("not found" in e.value for e in second.error)


def test_hosted_visitors_cannot_add_shared_documents(api, monkeypatch):
    monkeypatch.setenv("HOSTED_DEMO", "1")
    assert not [b for b in _visitor().button if "Ingest" in b.label]


def test_a_local_run_shows_everything(api, monkeypatch):
    monkeypatch.delenv("HOSTED_DEMO", raising=False)
    first, second = _visitor(), _visitor()

    _submit(first, "shared BLUEBIRD")
    second.run()

    assert "BLUEBIRD" in _screen(second)
    assert [b for b in second.button if "Ingest" in b.label]
