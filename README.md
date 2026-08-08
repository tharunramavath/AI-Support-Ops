# 🤖 AI Customer Support Operations Center

A production-grade, multi-agent AI system that automates customer support end-to-end —
from inbound ticket classification to drafting and sending replies — with a
**human-in-the-loop approval layer** for anything the system can't fully auto-resolve.

> **Production-ready**: configuration via `.env`, structured JSON logging, dependency
> health/readiness probes, graceful degradation when optional integrations are absent,
> LLM provider fallback (Gemini ↔ Groq), multi-worker-safe database initialisation,
> non-root Docker images, and a full testing suite.

---

## Table of Contents

- [Features](#features)
- [Architecture](#architecture)
- [Tech Stack](#tech-stack)
- [Getting Started](#getting-started)
  - [Docker (quick start)](#docker-quick-start)
  - [Local development (no containers)](#local-development-no-containers)
- [Configuration](#configuration)
- [Channel Integrations](#channel-integrations)
- [API Reference](#api-reference)
- [Testing](#testing)
- [Monitoring & Observability](#monitoring--observability)
- [Production Hardening](#production-hardening)
- [Project Structure](#project-structure)
- [Documentation](#documentation)
- [License](#license)

---

## Features

- **8 cooperative AI agents** orchestrated by LangGraph: dispatcher, intent, knowledge
  (RAG), priority, customer-history, policy, decision, and response.
- **Dependency-aware parallelism** — the five specialist agents run as concurrent waves
  so later agents automatically see the outputs of earlier ones.
- **Semantic knowledge base** (ChromaDB + sentence-transformers) with automatic fallback
  to an in-process vector store when the server is unreachable.
- **Human approval workflow** — drafts never reach the customer without an approver,
  except for `auto_reply` decisions that pass every policy gate.
- **Channel integration ready**: Gmail (OAuth2 + background poller) and Slack built in;
  API/webhooks out of the box.
- **Observability**: structured `structlog` output (JSON or pretty) + optional Langfuse
  tracing.
- **Resilience**: per-provider LLM fallback, graceful degradation of every agent, Redis
  fail-open caching, and dependency readiness checks.

---

## Architecture

```
Inbound Message (Gmail / Slack / WhatsApp / Website / API)
            │
            ▼
    ┌───────────────┐
    │  Dispatcher   │  ← Classifies: billing / technical / refund / sales / complaint
    │    Agent      │
    └───────┬───────┘
            │  Specialist fan-out (dependency-aware parallel waves)
            ▼
   Wave 1 (concurrent)
    ┌──────────────┬──────────────┬───────────────────┐
    ▼              ▼              ▼                   │
 Intent         Knowledge     Customer            (feeds wave 2)
 Agent           Agent (RAG)   History Agent
            │       │                 │
            ▼       ▼                 ▼
      Wave 2:  Priority Agent   (uses intent + history)
                 │  Wave 3: Policy Agent (uses intent + priority + history)
                 ▼
    ┌───────────────────────────────┐
    │          Decision Agent       │  ← Combines all signals, applies hard rules
    └───────────────┬───────────────┘
                    ▼
    ┌───────────────────────────────┐
    │          Response Agent       │  ← Writes channel-appropriate draft
    └───────────────┬───────────────┘
                    ▼
               Human Approval UI  (Streamlit)
                    │
                    ▼
               Send via Gmail / Slack / webhook
```

The workflow is defined in [`agents/graph.py`](agents/graph.py) using a LangGraph
`StateGraph`. Every node reads from and writes to a shared `SupportState` TypedDict
(see [`agents/models.py`](agents/models.py)).

The five specialist agents don't run all at once — they run in **dependency-aware waves**:

1. **Wave 1 (parallel):** `intent`, `knowledge`, and `customer_history` (produce signals
   used by the others).
2. **Wave 2:** `priority` (needs intent + customer history).
3. **Wave 3:** `policy` (needs intent + priority + customer history).

Later waves automatically receive the merged results of earlier waves, so priority and
policy are scored against real evidence. The workflow then converges at the **Decision
Agent**, which applies hard safety rules (critical → escalate; policy-mandated →
escalate) before any LLM call, then routes to the **Response Agent**.

See [docs/architecture.md](docs/architecture.md) and [docs/agents.md](docs/agents.md)
for the full design and per-agent contracts.

---

## Tech Stack

| Layer            | Technology                                                            |
| ---------------- | --------------------------------------------------------------------- |
| LLM              | Gemini 1.5 Flash (primary) + Groq LLaMA 3.1 8B (fallback)             |
| Orchestration    | LangGraph                                                              |
| Embeddings       | sentence-transformers `all-MiniLM-L6-v2`                               |
| Vector DB        | ChromaDB (persistent HTTP mode, in-process fallback)                   |
| Backend API      | FastAPI + Uvicorn                                                      |
| Database         | SQLite (SQLAlchemy async; PostgreSQL-ready)                            |
| Cache            | Redis (fail-open)                                                      |
| UI               | Streamlit                                                              |
| Monitoring       | structlog + optional Langfuse                                          |
| Evaluation       | DeepEval (eval suite in `tests/eval/`)                                 |
| Containers       | Docker + Docker Compose                                                |

---

## Getting Started

### Docker (quick start)

**Prerequisites**: Docker Desktop (or a Docker daemon) running.

```bash
# 1. Create your environment file and add an LLM API key
cp .env.example .env
#    edit .env → set GEMINI_API_KEY (or GROQ_API_KEY + LLM_PROVIDER=groq)

# 2. Build & start everything (API, UI, ChromaDB, Redis)
make up
#    or: docker compose up --build -d
```

**What you get:**

| Service    | URL                    | Notes                          |
| ---------- | ---------------------- | ------------------------------ |
| API        | http://localhost:8080  | FastAPI backend                |
| Swagger UI | http://localhost:8080/docs | Interactive API docs          |
| UI         | http://localhost:8501  | Streamlit operations center      |
| ChromaDB   | http://localhost:8000  | Vector store                    |
| Redis      | localhost:6379         | Cache / rate limiting           |

**Verify it's working:**

```bash
curl http://localhost:8080/health/ready   # {"status":"ready"}
```

Submit a test ticket:

```bash
curl -X POST http://localhost:8080/api/v1/tickets \
  -H "Content-Type: application/json" \
  -d '{"customer_email":"alice@example.com","customer_name":"Alice","channel":"api",
       "raw_message":"I was charged twice for my subscription and want a refund."}'
```

Then open the UI at http://localhost:8501 to watch the agents process it and approve the
draft.

> **Note**: without a real `GEMINI_API_KEY` / `GROQ_API_KEY`, agents log warnings and
> degrade gracefully — every ticket routes to `human_review`. Add a key to `.env` and run
> `make restart-api` to enable real LLM inference.

### Local development (no containers)

Use this when iterating on code with hot-reload, keeping only ChromaDB and Redis in
Docker.

```bash
# 1. Create venv + install runtime deps (+ optional dev tools)
python -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements.txt
pip install -r requirements-dev.txt  # optional: ruff, pre-commit, mypy

# 2. Start infrastructure only
make infra                            # docker compose up chromadb redis -d

# 3. Run the API (with reload)
make dev-api                          # uvicorn api.main:app --reload

# 4. Run the UI (separate terminal)
make dev-ui                           # streamlit run ui/app.py

# 5. Seed the knowledge base (optional — the API seeds demo data on startup)
make seed
```

> **Python version**: 3.11+ recommended. Python 3.13 is supported for the API but some
> heavy native deps (torch) may lag; the Docker image pins 3.11 for maximum stability.

---

## Configuration

All configuration is read from environment variables (see `.env.example` for the full
list). Key settings:

| Variable                      | Purpose                                            | Default                      |
| ----------------------------- | --------------------------------------------------- | ---------------------------- |
| `LLM_PROVIDER`                | Primary LLM: `gemini` or `groq`                     | `gemini`                     |
| `GEMINI_API_KEY`              | Gemini API key (required if provider=gemini)        | —                            |
| `GROQ_API_KEY`                | Groq API key (required if provider=groq)            | —                            |
| `LLM_FALLBACK_PROVIDER`       | Automatic fallback on rate-limit/errors             | `groq`                       |
| `EMBEDDING_MODEL`             | sentence-transformers model name                    | `all-MiniLM-L6-v2`           |
| `EMBEDDING_DEVICE`            | Embedding device (`cpu` / `cuda`)                   | `cpu`                        |
| `CHROMA_HOST` / `CHROMA_PORT` | Vector store address                                | `localhost` : `8000`         |
| `CHROMA_COLLECTION`           | ChromaDB collection name                            | `support_knowledge_base`     |
| `DATABASE_URL`                | SQLAlchemy async URL (SQLite default, PG-ready)     | `sqlite+aiosqlite:///…`      |
| `REDIS_URL`                   | Redis connection                                    | `redis://localhost:6379/0`   |
| `REDIS_TTL_SECONDS`           | Ticket-cache TTL (UI polling)                       | `3600`                       |
| `API_HOST` / `API_PORT`       | Bind address / port for the FastAPI server   | `0.0.0.0` : `8080` |
| `API_SECRET_KEY`              | Reserved — no auth middleware is implemented yet | dev placeholder              |
| `ALLOWED_ORIGINS`             | CORS origins (comma-separated) for the UI     | `http://localhost:8501`      |
| `COMPANY_NAME`                | Company name used across prompts & replies          | `Acme Corp`                  |
| `COMPANY_SLA_HOURS_*`        | SLA response hours per priority (low/medium/high/critical) | `72` / `24` / `4` / `1` |
| `GMAIL_CLIENT_ID/SECRET`      | Gmail OAuth2 (see [Channel Integrations](#channel-integrations)) | —            |
| `SLACK_BOT_TOKEN`             | Slack app token (see [Channel Integrations](#channel-integrations)) | — |
| `HUMAN_APPROVAL_SLACK_CHANNEL`| Slack channel for approval/escalation requests       | `#support-escalations`        |
| `HUMAN_APPROVAL_EMAIL`        | Reserved — no email-notification wiring exists yet     | — |
| `SLACK_SIGNING_SECRET`         | Reserved — no Slack webhook endpoints exist yet       | — |
| `SLACK_SUPPORT_CHANNEL`        | Reserved — replies go to the ticket's own channel     | `#support` |
| `GMAIL_POLL_INTERVAL_SECONDS`  | Gmail poller poll interval (seconds)                  | `60` |
| `INTERNAL_API_BASE`            | API base URL the Gmail poller posts tickets to        | `http://localhost:8080/api/v1` |
| `LANGFUSE_PUBLIC_KEY/SECRET`  | Langfuse tracing (optional)                          | —                            |
| `LANGFUSE_HOST`               | Langfuse host (self-hosted)                          | `https://cloud.langfuse.com`  |
| `LOG_LEVEL` / `LOG_FORMAT`    | Logging verbosity & format (`json` / `pretty`)       | `INFO` / `pretty`            |

### Company policies

Business rules live in [`config/policies.yaml`](config/policies.yaml) — refund windows,
SLA hours, escalation triggers, and auto-resolution constraints. Edit the file and
restart the API; no code changes needed.

---

## Channel Integrations

The system is channel-agnostic at intake (any source can POST a ticket to
`/api/v1/tickets`) and has first-class connectors for outbound delivery.

### Gmail

- **OAuth2** with credentials supplied via `GMAIL_CLIENT_ID` / `GMAIL_CLIENT_SECRET`.
  A token file is kept at `gmail_token_file` (default `./config/gmail_token.json`).
- **Reply delivery** — approved drafts are sent as replies via the Gmail API.
- **Inbound polling** — the optional background poller reads unread support email and
  submits it as tickets. Start it with `make poller` (or
  `docker compose --profile gmail up -d`) and tune the interval via
  `GMAIL_POLL_INTERVAL_SECONDS`.

### Slack

- **Reply delivery** — approved drafts post to a channel or DM via
  `SLACK_BOT_TOKEN`.
- **Approval & escalation notifications** — rich blocks with **Approve / Review / Reject**
  actions are posted to `HUMAN_APPROVAL_SLACK_CHANNEL` when a ticket needs human review.

### Other channels

WhatsApp, website forms, and webhooks are supported at ingest; delivery for these is
handled by your own systems (the ticket is marked approved/sent without an outbound call).

---

## API Reference

All endpoints are under `/api/v1` and return JSON (interactive docs at
`http://localhost:8080/docs`). Full request/response examples live in
[docs/api.md](docs/api.md).

```
POST   /api/v1/tickets                   Submit a ticket (202, async processing)
GET    /api/v1/tickets                   List tickets (filters: status, priority, category)
GET    /api/v1/tickets/{id}              Get ticket details
GET    /api/v1/tickets/{id}/status         Poll status (UI uses this)

GET    /api/v1/approvals/pending         List tickets awaiting approval
POST   /api/v1/approvals/{id}/approve    Approve & send (optionally edit draft)
POST   /api/v1/approvals/{id}/reject     Reject with notes

POST   /api/v1/knowledge/ingest          Add a document to the KB
GET    /api/v1/knowledge/search          Semantic search
GET    /api/v1/knowledge/documents       List documents
DELETE /api/v1/knowledge/{id}            Remove a document (SQL row + vector chunks)

POST   /api/v1/ingest/file               Upload PDF/DOCX/TXT/MD/HTML (max 10 MB)

GET    /api/v1/customers                 List customers
GET    /api/v1/customers/{email}/tickets Customer ticket history
PATCH  /api/v1/customers/{email}         Update VIP / tier / LTV

GET    /health                           Liveness probe
GET    /health/ready        Readiness (checks ChromaDB + Redis)
```

---

## Testing

```bash
# Unit tests — no LLM, no network, no running server
pytest tests/unit/ -v

# Integration tests — require a running API (defaults to localhost:8080)
TEST_API_BASE=http://localhost:8080 pytest tests/integration/ -v

# Evaluation tests — require real LLM API keys (DeepEval)
pytest tests/eval/ -v
```

To run unit tests inside the built Docker image (no local venv needed):

```bash
docker run --rm ai-support-ops-api pytest tests/unit/ -v
```

> The eval suite makes live LLM calls (Gemini + OpenAI-compatible DeepEval judges) and
> will incur API usage. Run it deliberately, not in CI on every push.

---

## Monitoring & Observability

- **Logging**: `structlog` produces key-value log lines. Set `LOG_FORMAT=json` in
  production for machine-parseable output.
- **Langfuse (optional)**: set `LANGFUSE_PUBLIC_KEY` / `LANGFUSE_SECRET_KEY` to trace
  ticket workflows, per-agent spans, and decision scores. The system runs fine without
  them — tracing is disabled automatically.
- **Health**: `/health` (liveness) and `/health/ready` (readiness — verifies ChromaDB
  and Redis). Docker Compose gates container health on readiness.

See [docs/monitoring.md](docs/monitoring.md) for alerting ideas and cost monitoring.

---

## Production Hardening

1. **Secrets**: replace `.env` values with a secret manager (AWS Secrets Manager / GCP
   Secret Manager / HashiCorp Vault) and inject via environment variables. `.env` and
   `data/` are git-ignored and excluded from Docker build contexts (`.dockerignore`).
2. **Database**: switch to PostgreSQL in `.env`:
   ```
   DATABASE_URL=postgresql+asyncpg://user:pass@postgres:5432/support_ops
   ```
   The customer-history agent maps async URLs to their sync driver automatically.
3. **Authentication**: the API has no auth out of the box. Add an OAuth2/JWT or an
   API-key middleware (`API_SECRET_KEY`) before exposing it publicly.
4. **Rate limits**: default 20 tickets/hour/customer, enforced in `check_rate_limit()` in
   [`db/cache.py`](db/cache.py) (the `max_per_hour` parameter). It is not
   env-configurable yet — adjust the default or pass an override at the call site.
5. **LLM costs**: Gemini 1.5 Flash is the cheapest Gemini model; monitor spend via
   Langfuse. Adjust `temperature`/model in [`agents/llm_factory.py`](agents/llm_factory.py).
6. **Backups**: `data/` (SQLite) and the `chroma_data` volume hold all state — snapshot
   them regularly.
7. **Images**: both Dockerfiles run as a non-root `appuser` and pin Python 3.11.

---

## Project Structure

```
├── agents/                  # LangGraph agent implementations
│   ├── prompts/             # System & human prompts per agent
│   ├── tools/               # Gmail / Slack integrations
│   ├── graph.py             # StateGraph definition + workflow entry point
│   ├── llm_factory.py       # LLM construction + provider fallback
│   ├── models.py            # Pydantic models, enums, shared state
│   └── <agent>_agent.py     # dispatcher, intent, knowledge, priority,
│                            #   customer_history, policy, decision, response
├── api/                     # FastAPI app
│   ├── routers/             # tickets, approvals, knowledge, ingestion, customers, health
│   └── main.py              # App factory, middleware, lifecycle
├── config/                  # pydantic-settings, logging, policies.yaml
├── db/                      # SQLAlchemy models/engine, Redis cache layer
├── docker/                  # Dockerfiles (api, ui)
├── docs/                    # Architecture, API, agents, deployment, monitoring, dev
├── monitoring/              # Langfuse tracing integration
├── scripts/                 # gmail_poller, seed_knowledge
├── tests/                   # unit/ integration/ eval/
├── ui/                      # Streamlit operations center
├── docker-compose.yml       # API + UI + ChromaDB + Redis (+ gmail poller profile)
├── Makefile                 # Common dev/ops commands
└── pyproject.toml           # ruff, pytest, project metadata
```

---

## Documentation

| Doc | Contents |
| --- | -------- |
| [docs/architecture.md](docs/architecture.md) | System design, data flow, agent responsibilities |
| [docs/agents.md](docs/agents.md) | Every agent: inputs, outputs, prompt contract, error handling |
| [docs/api.md](docs/api.md) | Full API reference with examples |
| [docs/deployment.md](docs/deployment.md) | Docker, secrets, scaling, production checklist |
| [docs/monitoring.md](docs/monitoring.md) | Logging, Langfuse, health probes, alerts |
| [docs/development.md](docs/development.md) | Setup, contributing, coding standards, testing |

---

## License

MIT License. See [LICENSE](LICENSE) for details.