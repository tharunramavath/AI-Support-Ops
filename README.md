# AI Customer Support Operations Center

A support ticket system built on LangGraph. Two LLM agents (triage and resolution)
read and write; ordinary code decides what happens. Replies are grounded in a
knowledge base through hybrid retrieval, every citation is checked, and anything
that fails a check waits for a person.

## Contents

- [How it works](#how-it-works)
- [Design decisions](#design-decisions)
- [Evaluation](#evaluation)
- [Tech Stack](#tech-stack)
- [Getting Started](#getting-started)
- [Configuration](#configuration)
- [Channel Integrations](#channel-integrations)
- [API Reference](#api-reference)
- [Testing](#testing)
- [Monitoring & Observability](#monitoring--observability)
- [Production Hardening](#production-hardening)
- [Project Structure](#project-structure)

---

## How it works

```
message
   │
load_context      code   account and past tickets (SQLite)
   │
triage            LLM    category, priority, sentiment, risk flags, search query
   │
   ├── risk flag or critical ───────────────────────────────┐
   │                                                        │
retrieve          code+LLM  BM25 + embeddings → fusion → LLM rerank
   │                                                        │
resolve           LLM    drafts a cited reply, may call tools
   │                                                        │
verify            code+LLM  quotes, numbers, grounding      │
   │                                                        │
finalize  ◄─────────────────────────────────────────────────┘
          code   policies.yaml decides: auto-reply / review / escalate /
                 assign engineer / ask for more information
```

- **Hybrid retrieval**: embeddings (ChromaDB) and BM25, combined by reciprocal rank
  fusion, then reranked by the LLM.
- **Tool calling**: the resolution agent can search again, check refund eligibility
  and read this customer's account. Tools are bound to the ticket, so the model
  cannot ask about anyone else.
- **Grounding checks**: each citation must quote a retrieved passage verbatim, and
  every number in a reply must appear in a cited passage, the customer's message or
  a tool result. Before an auto-reply, a second model call checks that the
  passages really answer the question.
- **Conversation memory**: follow-up messages are stored with the ticket and given
  to both agents.
- **Fail closed**: a failed step, an unreadable policy file or an unverified citation
  means a person reviews the reply.

## Design decisions

**Why two agents and not eight?** An earlier version had eight LLM agents, one per
concern. Most did not need a language model:

| Earlier agent | Now | Reason |
| --- | --- | --- |
| Dispatcher, intent, priority | one triage agent | same input, one classification task |
| Customer history | database query | counting tickets needs no model |
| Policy, decision | code reading `policies.yaml` | rules must be predictable and testable |
| Knowledge | retrieval pipeline | search, not reasoning |
| Response | resolution agent | now cites sources and uses tools |

This cuts a typical ticket from about 8 LLM calls to 3 or 4 (triage, rerank, resolve, and a grounding check).

**Why not let the model decide auto-reply?** A customer message is untrusted input.
The model describes it; code decides. A keyword backstop also raises security, legal,
fraud, breach and media flags even if the model is talked out of them.

**Why tool calling for output?** Arguments are validated against a schema. There is no
JSON to scrape out of free text.

**Limitations**

- Reranking is done by the LLM, not a dedicated cross-encoder.
- BM25 is rebuilt per query, which suits a small knowledge base only.
- The grounding check is a model judging a model, so it can be wrong.
- There is no authentication on the API.

## Evaluation

`python scripts/evaluate.py`, on `openai/gpt-oss-20b` via Groq. The set is small and
hand-written by the project itself, so treat it as a regression check, not a benchmark.

**Retrieval**, 24 questions over the five documents in `kb/`:

| Mode | recall@1 | recall@4 | MRR |
| --- | --- | --- | --- |
| Embeddings only | 0.79 | 1.00 | 0.90 |
| BM25 only | 0.67 | 0.79 | 0.71 |
| Hybrid (rank fusion) | 0.67 | 0.96 | 0.79 |
| Hybrid + LLM rerank | 1.00 | 1.00 | 1.00 |

Unweighted hybrid search alone ranks worse than embeddings here; reranking is what helps.

**Workflow**, 20 tickets. The primary model reached its daily token limit partway through, so
15 of the 62 model calls ran on the fallback:

| Measure | Result |
| --- | --- |
| Category accuracy | 19/20 |
| Must-escalate tickets escalated | 6/6 |
| Unsafe auto-replies | 0 |
| Answerable questions auto-replied | 6/6 |
| Drafts passing the citation check | 11/14 |
| Latency p50 / p95 | 2.2s / 3.2s |
| Average tokens per ticket | 2516 |

Latency is workflow time for one ticket at a time, without rate-limit waiting. An earlier
run without the grounding check auto-replied one question the documents did not answer;
the check was added for that case, so this result is not an independent test of it.

---

## Tech Stack

| Layer            | Technology                                                            |
| ---------------- | --------------------------------------------------------------------- |
| LLM              | Groq `gpt-oss-20b`, falling back to `gpt-oss-120b` (Gemini optional)             |
| Orchestration    | LangGraph                                                              |
| Embeddings       | sentence-transformers `all-MiniLM-L6-v2`                               |
| Retrieval        | ChromaDB + BM25, reciprocal rank fusion, LLM reranking                 |
| Backend API      | FastAPI + Uvicorn                                                      |
| Database         | SQLite (SQLAlchemy async; PostgreSQL-ready)                            |
| Cache            | Redis (fail-open)                                                      |
| UI               | Streamlit                                                              |
| Monitoring       | structlog + optional Langfuse                                          |
| Evaluation       | `scripts/evaluate.py` over a hand-written set                          |
| Containers       | Docker + Docker Compose                                                |

---

## Getting Started

### Docker (quick start)

**Prerequisites**: Docker Desktop (or a Docker daemon) running.

```bash
# 1. Create your environment file and add an LLM API key
cp .env.example .env
#    edit .env → set GROQ_API_KEY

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

Then open the UI at http://localhost:8501 to see the steps and citations, and approve
the draft.

> **Note**: without a working LLM key every ticket routes to `human_review`.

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

```

> **Python version**: 3.11+ recommended. Python 3.13 is supported for the API but some
> heavy native deps (torch) may lag; the Docker image pins 3.11 for maximum stability.

---

### Hosting on Streamlit Community Cloud (no Docker)

[`streamlit_app.py`](streamlit_app.py) runs the API and the UI in one process: the API
listens on localhost only, vector search runs in-process, SQLite holds the data and
Redis is not used.

1. Push the repository to GitHub.
2. On [share.streamlit.io](https://share.streamlit.io), create an app from the repository
   with `streamlit_app.py` as the main file.
3. In the app's **Secrets**, add the values from
   [`.streamlit/secrets.toml.example`](.streamlit/secrets.toml.example): your
   `GROQ_API_KEY`.

There is no login. Instead each browser session sees only the tickets and customers it
created, including in the approval queue, and reloading the page starts afresh. Adding
documents is turned off, because the knowledge base is shared. This keeps visitors out of
each other's screens in a demo; it is not access control for real customer data, so do not
add Gmail credentials to a public deployment.

Keep in mind:

- The disk is temporary, so tickets and added documents are lost when the app restarts.
- There is no rate limit without Redis, so visitors' tickets count against your Groq quota.
- The first start downloads the embedding model and takes a few minutes.

To try the same setup locally: `streamlit run streamlit_app.py`.

---

## Configuration

All configuration is read from environment variables (see `.env.example` for the full
list). Key settings:

| Variable                      | Purpose                                            | Default                      |
| ----------------------------- | --------------------------------------------------- | ---------------------------- |
| `LLM_PROVIDER`                | Primary LLM: `groq` or `gemini`                     | `groq`                       |
| `GROQ_MODEL` / `GROQ_FALLBACK_MODEL` | Groq models, tried in order          | `openai/gpt-oss-20b` / `-120b` |
| `RERANK_ENABLED`              | LLM reranking of search results                     | `true`                       |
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
| `ALLOWED_ORIGINS`             | CORS origins (comma-separated) for the UI     | `http://localhost:8501`      |
| `COMPANY_NAME`                | Company name used across prompts & replies          | `Acme Corp`                  |
| `COMPANY_SLA_HOURS_*`        | SLA response hours per priority (low/medium/high/critical) | `72` / `24` / `4` / `1` |
| `GMAIL_CLIENT_ID/SECRET`      | Gmail OAuth2 (see [Channel Integrations](#channel-integrations)) | —            |
| `SLACK_BOT_TOKEN`             | Slack app token (see [Channel Integrations](#channel-integrations)) | — |
| `HUMAN_APPROVAL_SLACK_CHANNEL`| Slack channel for approval/escalation requests       | `#support-escalations`        |
| `GMAIL_POLL_INTERVAL_SECONDS`  | Gmail poller poll interval (seconds)                  | `60` |
| `INTERNAL_API_BASE`            | API base URL the Gmail poller posts tickets to        | `http://localhost:8080/api/v1` |
| `LANGFUSE_PUBLIC_KEY/SECRET`  | Langfuse tracing (optional)                          | —                            |
| `LANGFUSE_HOST`               | Langfuse host (self-hosted)                          | `https://cloud.langfuse.com`  |
| `LOG_LEVEL` / `LOG_FORMAT`    | Logging verbosity & format (`json` / `pretty`)       | `INFO` / `pretty`            |

### Company policies

Business rules live in [`config/policies.yaml`](config/policies.yaml) — refund windows,
escalation triggers, and auto-resolution constraints. Edit the file and
restart the API; no code changes needed. SLA response hours are set separately, with the
`COMPANY_SLA_HOURS_*` environment variables.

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

Slack is used for **notifications only**. With `SLACK_BOT_TOKEN` set, a message is posted
to `HUMAN_APPROVAL_SLACK_CHANNEL` when a ticket needs approval or is escalated, with a
link to the Operations Center. Replies are not sent to customers over Slack; only Gmail
delivers replies.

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
POST   /api/v1/tickets/{id}/messages     Customer follow-up on a ticket
GET    /api/v1/tickets/{id}/messages     Conversation so far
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
pytest tests/unit/ -v                 # no API key or server needed
TEST_API_BASE=http://localhost:8080/api/v1 pytest tests/integration/ -v
python scripts/evaluate.py            # live LLM calls; uses API quota
```

GitHub Actions runs the unit tests on each push to `main` and on pull requests.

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
   The customer history lookup maps async URLs to their sync driver automatically.
3. **Authentication**: the API has no auth out of the box. Add an OAuth2/JWT or an
   API-key middleware before exposing it publicly.
4. **Rate limits**: default 20 tickets/hour/customer, enforced in `check_rate_limit()` in
   [`db/cache.py`](db/cache.py) (the `max_per_hour` parameter). It is not
   env-configurable yet — adjust the default or pass an override at the call site.
5. **LLM costs**: monitor spend via Langfuse. Models are set in [`config/settings.py`](config/settings.py) (`GROQ_MODEL`, `GROQ_FALLBACK_MODEL`).
6. **Backups**: `data/` (SQLite) and the `chroma_data` volume hold all state — snapshot
   them regularly.
7. **Images**: both Dockerfiles run as a non-root `appuser` and pin Python 3.11.

---

## Project Structure

```
agents/        graph.py, nodes.py (steps), policy.py (rules), citations.py, llm.py
retrieval/     chunking, BM25, ChromaDB store, hybrid search and reranking
kb/            knowledge base documents, loaded at startup
api/           FastAPI app and routers
db/            SQLAlchemy models and Redis cache
config/        settings, logging, policies.yaml
eval/          evaluation set and last results
ui/            Streamlit operations center
streamlit_app.py  runs API and UI in one process, for hosting
tests/         unit and integration tests
```

---

## Documentation

| Doc | Contents |
| --- | -------- |
| [docs/architecture.md](docs/architecture.md) | System design, data flow, persistence and security model |
| [docs/agents.md](docs/agents.md) | Each workflow step: what it does and what it writes |
| [docs/api.md](docs/api.md) | Full API reference with examples |
| [docs/deployment.md](docs/deployment.md) | Docker, secrets, scaling, production checklist |
| [docs/monitoring.md](docs/monitoring.md) | Logging, Langfuse, health probes, alerts |
| [docs/development.md](docs/development.md) | Setup, contributing, coding standards, testing |

---

## License

MIT License. See [LICENSE](LICENSE) for details.