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
agents/          # LangGraph agents + prompts + tools
  ├── graph.py          # workflow orchestration
  ├── llm_factory.py    # LLM construction + provider fallback
  ├── models.py         # Pydantic models, enums, SupportState
  ├── prompts/          # system/human prompt files
  ├── tools/            # gmail_client, slack_client
  └── <name>_agent.py   # one file per agent
api/             # FastAPI app (main.py, routers/)
config/          # pydantic-settings, logging, policies.yaml
db/              # SQLAlchemy models/engine, Redis cache
docs/            # this documentation
monitoring/      # Langfuse tracing
scripts/         # gmail_poller, seed_knowledge
tests/           # unit/ integration/ eval/
ui/              # Streamlit app
```

---

## Conventions

### Agents

- **One function per agent**, synchronous, taking `(message, state)` and returning
  `(result, message)` to match the LangGraph node signature.
- Every agent **never throws** on LLM failure — return a safe default so the workflow
  always completes (see the safe defaults table in [docs/agents.md](agents.md)).
- Use `chat_with_fallback()` (not `llm.invoke()`) for all model calls so provider
  failover is automatic.

### API

- Routers live in `api/routers/`, one module per resource, all mounted with an
  `/api/v1` prefix in `api/main.py`.
- Background work (the agent workflow) runs in a **thread pool**, never on the asyncio
  loop — agents do blocking I/O.

### Python style

- Formatting & linting: **ruff** (`make lint`, `make fmt`).
- Type hints on all public functions and Pydantic models.
- Docstrings on every module, class, and public function (numpy/google style).
- No commented-out dead code; no `print()` — use `logger`.

---

## Prompt Development

Prompts live in `agents/prompts/` and are loaded by the agents. When changing a prompt:

1. Update the prompt file.
2. Check the downstream parsing in the agent — results are parsed as JSON with a
   defensive extractor; keep the output schema identical.
3. Run the eval suite before merging:
   ```bash
   pytest tests/eval/ -v     # needs real LLM keys
   ```

---

## Testing

```bash
# Unit tests — no LLM, no network, no running server
make test                    # pytest tests/unit/ -v

# Integration tests — require a running API on localhost:8080
make test-integration        # TEST_API_BASE=http://localhost:8080 pytest tests/integration/ -v

# Evaluation tests — require real LLM keys (DeepEval; costs money)
make test-eval               # pytest tests/eval/ -v

# Coverage report
pytest tests/unit/ --cov=agents --cov=api --cov=db --cov-report=term-missing
```

### Writing tests

- **Unit tests** must not touch LLMs, Redis, ChromaDB, or the network. Mock
  `chat_with_fallback` and the vector store.
- Fixtures and test doubles live in `tests/unit/`. Pytest markers are registered in
  `pytest.ini` (`[pytest] markers = ...`).
- Integration tests are gated behind the `TEST_API_BASE` env var so they never run
  accidentally in CI without an environment.

---

## Pre-commit & CI

```bash
pre-commit install             # installs git hooks (ruff check/format)
pre-commit run --all-files     # run once against everything
```

CI should run: `ruff check .` → `pytest tests/unit/ -v` → `docker compose config`.
Add your own pipeline in your Git host (GitHub Actions / GitLab CI) — the repo is
tool-agnostic by design.

---

## Common Tasks

| Task                          | Command                                 |
| ----------------------------- | --------------------------------------- |
| Rebuild & restart everything  | `make up`                               |
| Restart just the API          | `make restart-api`                      |
| Seed the knowledge base       | `make seed`                             |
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
unreachable. Check logs for `llm_fallback` / `chroma_unavailable`, then set a real
`GEMINI_API_KEY` / `GROQ_API_KEY` and `make restart-api`.

**`/health/ready` returns 503** — ChromaDB or Redis isn't up; start with `make infra`
and re-check.

**UI can't reach the API** — the UI reads `API_BASE`. In Docker it defaults to
`http://api:8080/api/v1`; locally set it to `http://localhost:8080/api/v1` (the
`ui/app.py` default).

**Docker build is slow** — heavy deps (torch) are cached in the first build; subsequent
builds reuse layers unless `requirements.txt` changes.
