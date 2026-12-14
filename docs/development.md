# Development Guide

Everything you need to contribute to this project: setup, conventions, and how to run
and test your changes.

---

## Local Setup

**Requirements**: Python 3.11+ (3.13 works for the API), Docker Desktop.

```bash
# 1. Create a virtual environment
make venv                      # python -m venv .venv

# 2. Activate it
#    Windows:  .venv\Scripts\activate
#    macOS/Linux: source .venv/bin/activate

# 3. Install dependencies
make install                   # runtime + dev dependencies

# 4. Configure environment
cp .env.example .env           # add your LLM API key(s)

# 5. Start infrastructure (ChromaDB + Redis) in Docker
make infra

# 6. Run the API with hot-reload
make dev-api                   # uvicorn api.main:app --reload --port 8080

# 7. Run the UI (separate terminal)
make dev-ui                    # streamlit run ui/app.py
```

On startup the API seeds the knowledge base and demo customers, so you can submit
tickets to http://localhost:8080/docs immediately.

---

## Code Layout

```
agents/       graph.py, nodes.py (steps), policy.py (rules), citations.py, llm.py,
              models.py, prompts/, tools/ (gmail_tool.py, slack_tool.py)
retrieval/    chunking.py, bm25.py, store.py, search.py
kb/           knowledge base documents
api/          FastAPI app (main.py, routers/)
config/       settings, logging, policies.yaml
db/           SQLAlchemy models, Redis cache
eval/         evaluation set and last results
scripts/      evaluate.py, gmail_poller.py
tests/        unit/ and integration/
ui/           Streamlit app
streamlit_app.py  runs API and UI in one process, for hosting
```

---

## Conventions

- **Graph nodes** are synchronous functions `(state) -> dict` returning only the keys
  they change. A failed step logs an `error` entry, which blocks auto-reply.
- **Model calls** go through `agents.llm.structured()` or `call_tools()`, which handle
  model fallback. Do not call a client directly.
- **Rules** belong in `agents/policy.py` and `config/policies.yaml`, not in prompts.
- API routers live in `api/routers/`; blocking work runs off the event loop.

---

## Prompts

Prompts are in `agents/prompts/system_prompts.py`; the output schemas are the Pydantic
models in `agents/models.py`. After changing either, run:

```bash
python scripts/evaluate.py   # live LLM calls
```

---

## Testing

```bash
# Unit tests — no LLM, no network, no running server
make test                    # pytest tests/unit/ -v

# Integration tests — require a running API on localhost:8080
make test-integration        # TEST_API_BASE=http://localhost:8080/api/v1 pytest tests/integration/ -v

# Evaluation — requires real LLM keys
make eval                    # python scripts/evaluate.py

# Coverage report
pytest tests/unit/ --cov=agents --cov=api --cov=db --cov-report=term-missing
```

### Writing tests

- **Unit tests** must not touch LLMs, Redis, ChromaDB, or the network. Mock
  `agents.llm.call_tools` and the vector store.
- Shared test doubles are in `tests/conftest.py`.
- Integration tests are gated behind the `TEST_API_BASE` env var so they never run
  accidentally in CI without an environment.

---

## Pre-commit & CI

```bash
pre-commit install             # installs git hooks (ruff check/format)
pre-commit run --all-files     # run once against everything
```

GitHub Actions (`.github/workflows/ci.yml`) runs the unit tests on pushes to `main` and
on pull requests.

---

## Common Tasks

| Task                          | Command                                 |
| ----------------------------- | --------------------------------------- |
| Rebuild & restart everything  | `make up`                               |
| Restart just the API          | `make restart-api`                      |
| Run the Gmail poller once     | `docker compose --profile gmail up -d`  |
| Lint                          | `make lint`                             |
| Auto-format                   | `make fmt`                              |
| Validate compose file         | `docker compose config`                 |
| Debug logs in JSON            | `LOG_FORMAT=json LOG_LEVEL=DEBUG make dev-api` |

---

## Troubleshooting

**`ModuleNotFoundError: chromadb` on import** — ChromaDB pulls in heavy deps; use the
Docker image (`make up`) or a 3.11 venv where `requirements.txt` installs cleanly.

**Agents always return `human_review`** — the LLM keys are placeholders or the KB is
unreachable. Check logs for `llm_call_failed` / `retrieval_failed`, confirm the model names in `.env`
still exist, then set a real
`GROQ_API_KEY` and `make restart-api`.

**`/health/ready` returns 503** — ChromaDB or Redis isn't up; start with `make infra`
and re-check.

**UI can't reach the API** — the UI reads `API_BASE`. In Docker it defaults to
`http://api:8080/api/v1`; locally set it to `http://localhost:8080/api/v1` (the
`ui/app.py` default).

**Docker build is slow** — heavy deps (torch) are cached in the first build; subsequent
builds reuse layers unless `requirements.txt` changes.
