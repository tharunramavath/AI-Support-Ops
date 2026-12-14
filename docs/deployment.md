# Deployment

This guide covers running the system in production: infrastructure, secrets, scaling,
and a launch checklist.

---

## Single-process hosting

To host a demo without Docker, use `streamlit_app.py` on Streamlit Community Cloud. See
[the README](../README.md#hosting-on-streamlit-community-cloud-no-docker). The API is not
reachable from outside in that setup. There is no login: each browser session sees only what
it created, so use it for demos only.

---

## Infrastructure

### Docker Compose (recommended for most deployments)

The compose file defines five services:

| Service        | Image                     | Purpose                          | Health check          |
| -------------- | ------------------------- | -------------------------------- | --------------------- |
| `chromadb`     | `chromadb/chroma:latest`  | Vector store                     | TCP `:8000`           |
| `redis`        | `redis:7-alpine`          | Cache / dedup / rate limiting    | `redis-cli ping`      |
| `api`          | built from `docker/Dockerfile.api` | FastAPI backend          | `GET /health/ready`   |
| `streamlit`    | built from `docker/Dockerfile.ui`  | Streamlit operations center | —              |
| `gmail_poller` | built from `api` image    | Polls Gmail inbox                | — (compose profile)   |

```bash
# Build + start everything
docker compose up --build -d

# Logs
make logs          # docker compose logs -f

# Restart just the API after config changes
make restart-api
```

> **Gmail polling** is opt-in via the compose profile so teams not using Gmail aren't
> forced to set up OAuth:
>
> ```bash
> docker compose --profile gmail up -d gmail_poller
> ```

### Image details

Both Dockerfiles:

- Base: `python:3.11-slim`
- Install `requirements.txt` in a cached layer
- The API image also pre-downloads the embedding model (`HF_HOME=/app/.cache/huggingface`)
- Run as **non-root** `appuser` (UID 1001)

The `model_cache` volume keeps the embedding model for the API and poller containers.
The UI image only installs UI packages.

### Without Docker

```bash
make venv && make install        # local venv + pip install
make infra                       # docker compose up chromadb redis -d
make dev-api &                   # uvicorn api.main:app --reload --port 8080
make dev-ui &                    # streamlit run ui/app.py
```

---

## Environment & Secrets

All configuration comes from environment variables (see `.env.example`). In production:

1. **Never commit `.env`** — it's git-ignored and excluded from Docker build contexts.
2. Use a **secret manager** (Vault, AWS Secrets Manager, GCP Secret Manager) and inject
   the values as real environment variables rather than a committed file.
3. Required secrets:
   - `GROQ_API_KEY` (or `GEMINI_API_KEY` if you switch provider)
   - Gmail/Slack credentials only if you use those channels

---

## Authentication

The API ships **without** auth so it's easy to prototype. Before any public exposure,
add one of these (in `api/main.py` or a new middleware):

- **API-key header**: reject requests without a valid `X-API-Key` matching a secret you
  configure.
- **OAuth2/JWT**: protect `/api/v1/approvals/*` at minimum — the approval endpoints
  must never be reachable by anonymous users.

The Streamlit UI itself should sit behind an identity-aware proxy (SSO) in production.

---

## Database: Switching to PostgreSQL

SQLite is fine for low-to-moderate volume. For production concurrency, switch to
PostgreSQL:

```
DATABASE_URL=postgresql+asyncpg://support:support@postgres:5432/support_ops
```

- The customer lookup converts async URLs to sync automatically
  (`+asyncpg:` → `+psycopg2:`). Add `asyncpg` and `psycopg2-binary` to `requirements.txt`.
- Add a `postgres` service to compose and a `data` volume for persistence.
- Run schema creation once: `python -c "import asyncio; from db.database import init_db; asyncio.run(init_db())"`.

---

## Scaling

| Dimension        | Guidance                                                              |
| ---------------- | --------------------------------------------------------------------- |
| API workers      | Set `--workers` (default 2). The event loop is never blocked by agents (they run in a thread pool). |
| LLM quota        | The free Groq tier allows about 8,000 tokens per minute per model, a few tickets per minute. |
| Embeddings       | The embedding model loads once per process (cached). Keep replicas modest; each holds the model in RAM (~90 MB). |
| Redis            | Single instance suffices for cache/dedup/rate limits at small scale.  |
| ChromaDB         | Single instance fine; use the persistent HTTP client mode at scale.   |
| Queue depth      | Ticket processing is per-request in-process. For very high volume, move to a task queue (Celery/ARQ) with the agent as a worker. |

---

## Production Hardening Checklist

- [ ] Secrets in a secret manager, not `.env` in the repo
- [ ] Auth middleware added and enabled
- [ ] `ALLOWED_ORIGINS` restricted to your real UI domains
- [ ] `LOG_FORMAT=json` and log shipping (stdout → central collector)
- [ ] Langfuse keys configured for tracing
- [ ] PostgreSQL instead of SQLite (if expected concurrency is high)
- [ ] HTTPS termination (reverse proxy / ingress) in front of API and UI
- [ ] Rate limits tuned (`max_per_hour` in `db/cache.py`)
- [ ] `config/policies.yaml` reviewed against your actual SLAs
- [ ] Backups scheduled for `data/` volume and `chroma_data` volume
- [ ] Non-root images confirmed (`docker run --user 1001` works)
- [ ] `/health/ready` wired into your orchestrator's readiness gate
- [ ] Evaluation (`scripts/evaluate.py`) run before a major prompt change
- [ ] Gmail poller in a separate process/profile, with its own health check

---

## Rollback & Recovery

- **Images are immutable**: rebuild a previous tag to roll back a bad release.
- **State**: if a bad release corrupts the SQLite DB or Chroma collection, restore from
  your `data/` and `chroma_data` snapshots — the schema is created idempotently.
- **Prompt/config changes**: `config/policies.yaml` and prompt files are read at
  startup; a bad policy change is reversible by restarting the API with the previous
  file in place.
