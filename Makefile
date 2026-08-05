# ────────────────────────────────────────────────────────────────────────────
# AI Customer Support Operations Center — Makefile
# Common development & operations tasks. Run `make help` for the full list.
#
# Requires: docker + docker compose (or a local Python venv for `make dev-*`).
# ────────────────────────────────────────────────────────────────────────────

SHELL := /bin/bash

.PHONY: help

help: ## Show available targets
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | \
		awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-24s\033[0m %s\n", $$1, $$2}'

# ── Setup ────────────────────────────────────────────────────────────────────

env: ## Create .env from the template (idempotent, never overwrites)
	@test -f .env || cp .env.example .env
	@echo "✓ .env ready — edit it and add your GEMINI_API_KEY (or GROQ_API_KEY)"

# ── Docker lifecycle ─────────────────────────────────────────────────────────

up: ## Build & start the full stack (API, UI, ChromaDB, Redis)
	docker compose up --build -d

down: ## Stop and remove all containers
	docker compose down

logs: ## Tail logs from all services
	docker compose logs -f --tail=200

ps: ## Show running services and health
	docker compose ps

restart-api: ## Rebuild & restart just the API (fast iteration)
	docker compose up -d --build api

# ── Local development (no containers for app code) ───────────────────────────

venv: ## Create a Python virtualenv
	python -m venv .venv

install: ## Install Python dependencies into .venv
	.venv/bin/pip install -r requirements.txt

infra: ## Start only ChromaDB + Redis via Docker
	docker compose up chromadb redis -d

dev-api: ## Run the FastAPI app locally (requires .venv + infra)
	.venv/bin/uvicorn api.main:app --host 0.0.0.0 --port 8080 --reload

dev-ui: ## Run the Streamlit UI locally (requires .venv + running API)
	.venv/bin/streamlit run ui/app.py

seed: ## Seed the knowledge base via the running API
	.venv/bin/python scripts/seed_knowledge.py

# ── Quality gates ────────────────────────────────────────────────────────────

test: ## Run the unit test suite (no LLM / network needed)
	.venv/bin/pytest tests/unit/ -v

test-all: ## Run all tests that can run without a server / keys
	.venv/bin/pytest tests/unit/ -v

test-integration: ## Run integration tests (requires running API on localhost:8080)
	TEST_API_BASE=$${TEST_API_BASE:-http://localhost:8080} .venv/bin/pytest tests/integration/ -v

test-eval: ## Run eval tests (requires real LLM API keys; incurs API cost)
	.venv/bin/pytest tests/eval/ -v

lint: ## Run ruff linter + formatter check (if installed)
	@ruff check . || echo "→ pip install ruff to enable linting"

fmt: ## Auto-format with ruff
	@ruff format . || echo "→ pip install ruff to enable formatting"

# ── Gmail integration ────────────────────────────────────────────────────────

poller: ## Start the Gmail poller service
	docker compose --profile gmail up gmail_poller
