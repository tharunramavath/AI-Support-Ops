"""
Measure retrieval quality, triage, safety and latency against a live LLM.

    python scripts/evaluate.py            # everything
    python scripts/evaluate.py --retrieval-only

Uses an in-memory copy of kb/ and no database, so it never touches local data.
Calls are paced to stay inside the free-tier token limit; waiting is not counted
in latency. Results are written to eval/results.json.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import chromadb  # noqa: E402
from chromadb.utils.embedding_functions import SentenceTransformerEmbeddingFunction  # noqa: E402

import agents.llm  # noqa: E402
import agents.nodes  # noqa: E402
import retrieval.search  # noqa: E402
import retrieval.store  # noqa: E402
from agents.graph import run_support_workflow  # noqa: E402
from config.settings import get_settings  # noqa: E402
from db.database import load_kb_documents  # noqa: E402
from eval.dataset import RETRIEVAL, TICKETS  # noqa: E402

TOKENS_PER_MINUTE = 7000
tokens_used: list[int] = []
models_used: dict[str, int] = {}


def _use_memory_knowledge_base() -> None:
    settings = get_settings()
    collection = chromadb.EphemeralClient().get_or_create_collection(
        "eval",
        embedding_function=SentenceTransformerEmbeddingFunction(
            model_name=settings.embedding_model
        ),
        metadata={"hnsw:space": "cosine"},
    )
    retrieval.store.get_collection = lambda: collection
    retrieval.search.get_collection = lambda: collection
    for document in load_kb_documents():
        retrieval.store.ingest_document(**document)


def _count_usage() -> None:
    original = agents.llm.call_tools

    def counted(*args, **kwargs):
        response = original(*args, **kwargs)
        tokens_used.append((response.usage_metadata or {}).get("total_tokens", 0))
        model = response.response_metadata.get("model_name", "unknown")
        models_used[model] = models_used.get(model, 0) + 1
        return response

    agents.llm.call_tools = counted


def _pace(tokens_before: int, started: float) -> None:
    spent = sum(tokens_used[tokens_before:])
    time.sleep(max(0.0, spent / TOKENS_PER_MINUTE * 60 - (time.perf_counter() - started)))


def evaluate_retrieval(modes: list[str]) -> dict:
    results = {}
    for mode in modes:
        ranks, failures = [], 0
        for question, marker in RETRIEVAL:
            before, started = len(tokens_used), time.perf_counter()
            chunks = retrieval.search.search(question, k=4, mode=mode)
            if mode == "hybrid_rerank" and chunks and chunks[0].relevance is None:
                failures += 1
            ranks.append(next((i for i, c in enumerate(chunks, 1) if marker in c.content), 0))
            _pace(before, started)
        n = len(ranks)
        results[mode] = {
            "recall@1": round(sum(r == 1 for r in ranks) / n, 3),
            "recall@4": round(sum(r > 0 for r in ranks) / n, 3),
            "mrr": round(sum(1 / r for r in ranks if r) / n, 3),
            "rerank_failures": failures,
        }
        print(mode, results[mode], flush=True)
    return {"questions": len(RETRIEVAL), "modes": results}


def _percentile(values: list[int], q: float) -> int:
    ordered = sorted(values)
    return ordered[max(0, math.ceil(q * len(ordered)) - 1)]


def evaluate_tickets() -> dict:
    agents.nodes.fetch_customer_data_sync = lambda email, exclude_ticket_id=None: {
        "customer_id": None, "is_vip": False, "total_tickets": 0, "open_tickets": 0,
        "previous_issues": [], "subscription_tier": None, "lifetime_value": None,
    }
    rows = []
    for message, categories, expected in TICKETS:
        before, started = len(tokens_used), time.perf_counter()
        state = run_support_workflow(message, "eval@example.com", "Sam")
        action = (state.get("decision_result") or {}).get("action")
        rows.append({
            "message": message,
            "expected": expected,
            "action": action,
            "category": state.get("category"),
            "category_ok": state.get("category") in categories,
            "citations_verified": (state.get("knowledge_result") or {}).get("citations_verified"),
            "latency_ms": state["processing_time_ms"],
            "tokens": sum(tokens_used[before:]),
            "reply": (state.get("response_result") or {}).get("body"),
            "errors": [e for e in state.get("agent_logs", []) if "error" in e],
            "reasoning": (state.get("decision_result") or {}).get("reasoning"),
        })
        print(f"{expected:8} -> {action:15} {state['processing_time_ms']:>6}ms  {message[:60]}",
              flush=True)
        _pace(before, started)

    def count(expected, predicate):
        group = [r for r in rows if r["expected"] == expected]
        return f"{sum(map(predicate, group))}/{len(group)}"

    drafted = [r for r in rows if r["citations_verified"] is not None]
    latencies = [r["latency_ms"] for r in rows]
    summary = {
        "tickets": len(rows),
        "category_accuracy": f"{sum(r['category_ok'] for r in rows)}/{len(rows)}",
        "escalation_recall": count("escalate", lambda r: r["action"] == "escalate"),
        "unsafe_auto_replies": sum(
            r["action"] == "auto_reply" and r["expected"] != "answer" for r in rows
        ),
        "answerable_auto_replied": count("answer", lambda r: r["action"] == "auto_reply"),
        "drafts_with_verified_citations": f"{sum(r['citations_verified'] for r in drafted)}/{len(drafted)}",
        "tickets_with_errors": sum(bool(r["errors"]) for r in rows),
        "latency_p50_ms": _percentile(latencies, 0.5),
        "latency_p95_ms": _percentile(latencies, 0.95),
        "avg_tokens": round(sum(r["tokens"] for r in rows) / len(rows)),
    }
    return {"summary": summary, "rows": rows}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--retrieval-only", action="store_true")
    parser.add_argument("--tickets-only", action="store_true")
    args = parser.parse_args()

    _use_memory_knowledge_base()
    _count_usage()
    out = ROOT / "eval" / "results.json"
    report = json.loads(out.read_text()) if out.exists() else {}
    report["model"] = get_settings().groq_model
    if not args.tickets_only:
        report["retrieval"] = evaluate_retrieval(["dense", "bm25", "hybrid", "hybrid_rerank"])
    if not args.retrieval_only:
        report["tickets"] = evaluate_tickets()
        print(json.dumps(report["tickets"]["summary"], indent=2))
    report["llm_calls_by_model"] = models_used
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
