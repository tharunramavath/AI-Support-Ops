# Agents

Every agent lives in [`agents/`](../agents/) and is a node in the LangGraph
[`StateGraph`](../agents/graph.py). Each agent is a **synchronous function** that reads
the shared `SupportState`, optionally calls an LLM, and writes a typed result back.

All LLM calls go through [`chat_with_fallback()`](../agents/llm_factory.py), which
switches to a secondary provider (Gemini ↔ Groq) on rate limits, timeouts, or errors.

---

## 1. Dispatcher Agent

**File**: `dispatcher_agent.py`

- **Input**: `raw_message`, optional `channel`
- **Output**: `category` — one of `billing`, `technical`, `refund`, `sales`,
  `complaint`, `general`
- **Prompt**: [`prompts/dispatcher.txt`](../agents/prompts/dispatcher.txt)

Classifies the message into a support category using a low-temperature LLM call. On
failure returns `general` so the pipeline always proceeds.

---

## 2. Intent Agent

**File**: `intent_agent.py`

- **Input**: message, category
- **Output**: `intent_result` — `IntentResult` with:
  - `intent`: short verb phrase (e.g. *request refund*)
  - `sentiment`: `positive` / `neutral` / `negative`
  - `entities`: extracted order IDs, product names, amounts
  - `urgency`: `low` / `medium` / `high` (free-text analysis)
- **Prompt**: [`prompts/intent_agent.txt`](../agents/prompts/intent_agent.txt)

Normalises sentiment values case-insensitively so downstream rules always see a
canonical value. Failure → neutral sentiment, low urgency, empty entities.

---

## 3. Knowledge Agent (RAG)

**File**: `knowledge_agent.py`

- **Input**: message, category
- **Output**: `knowledge_result` — `KnowledgeResult` with:
  - `answer`: LLM synthesised answer grounded in the KB
  - `sources`: cited document IDs
  - `confidence`: `high` / `medium` / `low` (needs a "high" for auto-reply)
  - `retrieved_docs`: raw retrieved chunks (for the UI "evidence" tab)
  - `kb_available`: whether retrieval succeeded
- **Vector store**: `_get_vector_store()` — **cached per process** (`lru_cache`) so the
  connection is reused across requests. Tries the remote ChromaDB; falls back to an
  in-process persistent client at `data/chroma`.

The retrieval prompt instructs the model to answer **only from the provided chunks**,
mark "I don't have that info" when the KB doesn't cover the topic, and never invent
facts. On any error, `kb_available` is `False` and the agent returns a safe default —
this is what forces `human_review` when the KB is unreachable.

---

## 4. Priority Agent

**File**: `priority_agent.py`

- **Input**: intent result, customer history, channel
- **Output**: `priority_result` — `PriorityResult` with:
  - `score`: 0–100
  - `priority`: `critical` / `high` / `medium` / `low`
  - `sla_hours`: hours the team has to respond
  - `reason`: one-line justification

Uses a deterministic scoring rubric (urgency, VIP status, sentiment, refund keywords,
customer lifetime value) plus an LLM to normalise edge cases. Failure → `medium` / 50.

**SLA mapping** (see `map_priority_to_sla`):

| Priority  | SLA hours |
| --------- | --------- |
| critical  | 2         |
| high      | 4         |
| medium    | 8         |
| low       | 24        |

---

## 5. Customer History Agent

**File**: `customer_history_agent.py`

- **Input**: `customer_email`
- **Output**: `customer_history_result` — `CustomerHistoryResult` with:
  - `is_vip` / `customer_tier` (`vip` / `pro` / `starter`)
  - `past_ticket_count`
  - `account_health_score` (0–10)
  - `notes`: LLM summary of account context
- **Storage**: queries the SQLite DB directly (sync session). Converts the async
  `DATABASE_URL` to its sync equivalent automatically (`sqlite+aiosqlite: → sqlite:`,
  `postgresql+asyncpg: → postgresql+psycopg2:`).

Failure → `is_vip=False`, `customer_tier='starter'`, `account_health_score=5`. Demo
customers are seeded on startup (`alice@example.com` VIP, `bob@example.com` pro,
`carol@example.com` starter).

---

## 6. Policy Agent

**File**: `policy_agent.py`

- **Input**: intent result, priority result, customer history result
- **Output**: `policy_result` — `PolicyResult` with:
  - `applicable_policies`: list of matching policy titles
  - `policy_notes`: what each policy implies for this ticket
  - `auto_resolution_allowed`: boolean
- **Policies**: [`config/policies.yaml`](../config/policies.yaml) — refund windows,
  SLA commitments, escalation triggers, auto-reply eligibility.

The policy path is resolved relative to the file (`Path(__file__).parent.parent /
config/policies.yaml`) so it works identically from Docker, repo root, or any CWD.

---

## 7. Decision Agent

**File**: `decision_agent.py`

- **Input**: all five specialist results
- **Output**: `decision_result` — `DecisionResult` with:
  - `action`: `auto_reply` / `escalate` / `assign_engineer` / `ask_more_info` /
    `human_review`
  - `confidence`: 0–100
  - `reasoning`: readable justification
  - `suggested_assignee`: engineer/tier hint

**Hard rules run before any LLM call** (non-negotiable):

1. Priority `critical` → always `escalate`.
2. Any applicable policy that mandates escalation → always `escalate`.
3. Otherwise, an LLM picks the action from the evidence; if no action scores well,
   default to `human_review`.

LLM failure → `human_review` (never auto-reply on error).

---

## 8. Response Agent

**File**: `response_agent.py`

- **Input**: everything in state
- **Output**: `response_result` — `ResponseResult` with:
  - `subject`, `body` (markdown)
  - `approval_required`: boolean
  - `sentiment`, `tone` metadata

The prompt adapts tone to the customer's sentiment and history, forbids fabricating
information, and keeps responses concise. **No LLM call is made if the decision was
`human_review`** — the draft is skipped and the human handles it.

---

## LLM Factory & Fallback

**File**: `llm_factory.py`

```python
from agents.llm_factory import get_llm, chat_with_fallback

model = get_llm(provider="gemini", model="gemini-1.5-flash")
reply = chat_with_fallback([
    {"role": "system", "content": "... prompt ..."},
    {"role": "user", "content": "... message ..."},
])
```

- `get_llm()` returns a **cached** LangChain chat model per (provider, model) pair.
- `chat_with_fallback(messages)` calls the primary provider, and on
  rate-limit/timeout/API error retries the fallback provider (tenacity, 2 retries).
- If both fail it re-raises — callers (agents) degrade to safe defaults.

---

## Prompt Contract

Prompts live in [`agents/prompts/`](../agents/prompts/). All system prompts share
conventions:

- Output must be **valid JSON** matching a documented schema (parsed defensively with a
  JSON-extraction helper).
- No internal implementation details (agent names, frameworks) are ever revealed to
  customers — the eval suite asserts this.
- Temperature is kept low for classification/extraction tasks to maximise determinism.
