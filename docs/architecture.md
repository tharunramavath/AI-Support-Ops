# Architecture

This document explains how the AI Customer Support Operations Center is designed,
how data flows through the system, and the responsibilities of each component.

---

## Overview

The system is a **multi-agent pipeline**: an incoming customer message is normalised
into a `SupportState` (a shared dictionary/TypedDict) that is passed through a
LangGraph `StateGraph`. Each node is an *agent* that reads the state, performs work
(often calling an LLM), and writes its structured result back into the state.

The pipeline is intentionally **fan-out / fan-in**:

1. **Dispatcher** runs first (single node).
2. Five **specialist agents** run in parallel.
3. The **Decision Agent** combines all outputs.
4. The **Response Agent** writes the final draft.
5. The ticket enters the **human approval** workflow (unless auto-resolved).

---

## Component Diagram

```
                        ┌────────────────────┐
  inbound message ───►  │      Dispatcher     │   category
   (API / Gmail /       └─────────┬──────────┘
     Slack / form)                 │
                                   ▼
        ┌───────────────────────────────────────────────┐
        │           Parallel specialist fan-out         │
        │            (ThreadPoolExecutor, 5 workers)    │
        │                                               │
        │   intent      knowledge      priority         │
        │   agent       agent (RAG)    agent            │
        │                                               │
        │   customer_history   policy                   │
        │   agent              agent                    │
        └───────────────┬───────────────────────────────┘
                        │  all five results merged
                        ▼
               ┌─────────────────┐
               │  Decision Agent  │  action: auto_reply / escalate /
               └────────┬────────┘   assign_engineer / ask_more_info /
                        │            human_review
                        ▼
               ┌─────────────────┐
               │  Response Agent  │  channel-appropriate draft
               └────────┬────────┘
                        ▼
              Human Approval UI (Streamlit)
                        │
                        ▼
              Delivery: Gmail / Slack / webhook
```

---

## Data Flow & State

### The `SupportState` TypedDict

Every agent reads from and writes to a shared `SupportState` (defined in
[`agents/models.py`](../agents/models.py)). Key fields:

| Field | Writer | Purpose |
| ----- | ------ | ------- |
| `raw_message` | input | Original customer message |
| `category` | dispatcher | One of billing/technical/refund/sales/complaint/general |
| `intent_result` | intent | Intent, sentiment, entities, urgency |
| `knowledge_result` | knowledge | Retrieved docs, answer summary, confidence |
| `priority_result` | priority | 0–100 score, priority bucket, SLA hours |
| `customer_history_result` | customer_history | VIP status, ticket counts, account health |
| `policy_result` | policy | Applicable policies, auto-resolution allowed? |
| `decision_result` | decision | Final action + reasoning |
| `response_result` | response | Draft subject/body, approval required? |
| `agent_logs` | all | Structured per-agent telemetry |
| `status`, `error` | workflow | Lifecycle tracking |

### Parallelism

`parallel_specialists()` in [`agents/graph.py`](../agents/graph.py) submits the five
specialist agents to a `ThreadPoolExecutor(max_workers=5)`. Each agent is a plain
**synchronous** function — important because the workflow itself runs in a worker
thread (from `tickets.py`), never on the asyncio event loop.

Results are merged back key-by-key. `agent_logs` entries from the parallel run are
deduplicated so the same entry doesn't appear twice.

---

## Agent Responsibilities

| Agent | Reads | Writes | Notes |
| ----- | ----- | ------ | ----- |
| **Dispatcher** | raw_message | category | Always first node |
| **Intent** | message, category | intent_result | Sentiment normalisation |
| **Knowledge** | message, category | knowledge_result | RAG: ChromaDB → LLM synthesis |
| **Priority** | intent, history | priority_result | Score + SLA mapping |
| **Customer History** | customer_email | customer_history_result | Sync DB query → LLM health |
| **Policy** | intent, priority, history | policy_result | YAML policies → applicability |
| **Decision** | all five results | decision_result | Hard rules + LLM for the rest |
| **Response** | everything | response_result | Tone/channel adapted draft |

See [docs/agents.md](agents.md) for the detailed per-agent contract.

---

## Persistence

Two stores keep the system consistent:

1. **SQLite** (via SQLAlchemy async): customers, tickets, knowledge-document metadata,
   agent-run logs. Tables are created idempotently with `checkfirst=True` so multiple
   uvicorn workers can start concurrently without racing on `CREATE TABLE`.
2. **ChromaDB**: the vector index holding embedded document chunks. The API keeps a
   `KnowledgeDocument` row for every chunk group so the `/knowledge/documents`
   endpoint and the vector store stay consistent.

**Cache (Redis)**: ticket state is cached for fast UI polling; the same message+email
within 5 minutes is deduplicated; inbound rate limits (20/hour/customer) are enforced.
All Redis operations **fail open** — if Redis is down the system keeps working (with a
warning log) rather than rejecting tickets.

---

## Failure Modes & Graceful Degradation

Every agent wraps its logic in `try/except` and returns a **safe default** on failure
(e.g. `unknown` category, `medium` priority, `human_review` decision). This means:

- A dead LLM provider → agents log errors, defaults are used, ticket routes to
  `human_review`.
- A dead ChromaDB → `_get_vector_store()` falls back to an in-process persistent client.
- A dead Redis → cache/dedup/rate-limit all fail open.
- A dead Langfuse → tracing disabled automatically.
- Unconfigured Gmail/Slack → only the delivery step is affected, never ticket intake.

The **Decision Agent** also enforces hard safety rules *before* any LLM call:
critical priority → always `escalate`; policy-mandated escalation → always `escalate`.

---

## Concurrency & Multi-Worker Safety

The Docker API container runs **2 uvicorn workers**. Points of care:

- `init_db()` uses `checkfirst=True` → no `table already exists` race.
- `seed_demo_data()` is idempotent (skips existing customers/docs).
- SQLite writes are short-lived; for high write concurrency, switch to PostgreSQL
  (see [docs/deployment.md](deployment.md)).

---

## Security Model

- **Human-in-the-loop**: `auto_reply` is the only action that bypasses approval, and it
  requires the policy agent to allow it **and** a high-confidence KB answer.
- **No internal leakage**: the Response Agent prompt forbids revealing agent names,
  frameworks, or internal processes; the eval suite asserts this.
- **Non-root containers** and `.dockerignore` keep secrets out of image layers.
- **CORS** restricted to configured UI origins; global error handler returns generic
  500 messages instead of stack traces.
