"""
FastAPI application entry point.

Registers all API routers, configures logging and CORS, and wires the
application lifecycle (database initialisation + demo data seeding).

Run locally with:
    uvicorn api.main:app --host 0.0.0.0 --port 8080 --reload
"""
from __future__ import annotations

import time
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from api.routers import tickets, knowledge, approvals, customers, health, ingestion
from config.logging_config import configure_logging
from config.settings import get_settings
from db.database import init_db, seed_demo_data
from monitoring.tracer import flush_traces

log = structlog.get_logger(__name__)
settings = get_settings()

# Centralise app metadata so routers and docs stay in sync.
APP_NAME = "AI Customer Support Operations Center"
APP_VERSION = "1.0.0"


@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Application lifecycle.

    Startup:
      - Configure structured logging (once).
      - Create DB tables if they don't exist (idempotent, multi-worker safe).
      - Seed demo customers + knowledge base documents.
    Shutdown:
      - Flush any pending Langfuse traces.
    """
    configure_logging()
    log.info("startup_begin", company=settings.company_name)
    await init_db()
    await seed_demo_data()
    log.info("startup_complete")
    yield
    flush_traces()
    log.info("shutdown_complete")


app = FastAPI(
    title=APP_NAME,
    description="Multi-agent AI system for end-to-end customer support automation",
    version=APP_VERSION,
    lifespan=lifespan,
    docs_url="/docs",
    redoc_url="/redoc",
)

# CORS: restrict browser-based callers to the configured UI origins.
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.allowed_origins_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def log_requests(request: Request, call_next):
    """Log every HTTP request with latency (structured, key=value format)."""
    start = time.perf_counter()
    response = await call_next(request)
    elapsed = (time.perf_counter() - start) * 1000
    log.info(
        "http_request",
        method=request.method,
        path=request.url.path,
        status=response.status_code,
        latency_ms=round(elapsed),
    )
    return response


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    """
    Catch-all handler.

    Logs the full exception server-side but returns a generic message to the
    client to avoid leaking internal details in production.
    """
    log.error("unhandled_exception", path=request.url.path, error=str(exc), exc_info=exc)
    return JSONResponse(
        status_code=500,
        content={"detail": "Internal server error"},
    )


# Routers
app.include_router(health.router, tags=["health"])
app.include_router(tickets.router, prefix="/api/v1/tickets", tags=["tickets"])
app.include_router(approvals.router, prefix="/api/v1/approvals", tags=["approvals"])
app.include_router(knowledge.router, prefix="/api/v1/knowledge", tags=["knowledge"])
app.include_router(ingestion.router, prefix="/api/v1/ingest", tags=["ingestion"])
app.include_router(customers.router, prefix="/api/v1/customers", tags=["customers"])
