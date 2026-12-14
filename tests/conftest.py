"""Shared fixtures: an in-memory knowledge base and a scripted LLM."""
from __future__ import annotations

import pytest
from langchain_core.messages import AIMessage


class FakeCollection:
    """Stands in for ChromaDB. Dense order is the insertion order."""

    def __init__(self, documents: dict[str, str]):
        self.documents = documents

    def get(self, include=None, where=None):
        ids = list(self.documents)
        return {
            "ids": ids,
            "documents": [self.documents[i] for i in ids],
            "metadatas": [{"title": i.split("_")[0]} for i in ids],
        }

    def query(self, query_texts, n_results, include=None):
        return {"ids": [list(self.documents)[:n_results]]}


@pytest.fixture
def knowledge_base(monkeypatch):
    import retrieval.search

    collection = FakeCollection(
        {
            "plans_0": "Plans\nThe Pro plan costs $79 per month and allows 25 users.",
            "reset_0": "Password Reset\nThe reset link expires in 24 hours. Check your spam folder.",
            "limits_0": "Rate Limits\nA 429 Too Many Requests error means the limit was exceeded.",
        }
    )
    monkeypatch.setattr(retrieval.search, "get_collection", lambda: collection)
    return collection


@pytest.fixture
def scripted_llm(monkeypatch):
    """
    Replace the model. Set `script[tool_name]` to the arguments it should return,
    or to a list of (tool_name, args) steps under "resolve".
    """
    import agents.llm

    script: dict = {}

    def message(name, args, n=0):
        return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": f"c{n}"}])

    def call_tools(messages, tools, tool_choice="required", validate=None):
        names = [getattr(t, "name", getattr(t, "__name__", "")) for t in tools]
        if "submit_reply" in names:
            name, args = script["resolve"].pop(0)
            return message(name, args, len(messages))
        return message(names[0], script[names[0]])

    monkeypatch.setattr(agents.llm, "call_tools", call_tools)
    return script
