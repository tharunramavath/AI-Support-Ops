"""
Health check endpoints.

GET /health        — liveness probe (is the process up?).
GET /health/ready  — readiness probe (are ChromaDB & Redis reachable?).

Docker/k8s orchestration should use /health/ready for readiness gating and
/health for liveness. Both return HTTP 200 when healthy.
"""
from __future__ import annotations

import structlog
from fastapi import APIRouter
from fastapi.responses import JSONResponse

from config.settings import get_settings

log = structlog.get_logger(__name__)
router = APIRouter()


@router.get("/health")
async def health():
    """Liveness check — returns 200 as long as the process is serving requests."""
    return {"status": "ok", "company": get_settings().company_name}


@router.get("/health/ready")
async def ready():
    """
    Readiness check — verifies the core dependencies the API depends on:
      * ChromaDB (vector store) heartbeat
      * Redis (cache/rate-limiter) ping

    Dependencies that are optional (Langfuse, Gmail, Slack) are intentionally
    NOT gated here — the system degrades gracefully without them.
    """
    failures: list[str] = []

    # ChromaDB heartbeat
    try:
        from agents.knowledge_agent import _get_vector_store

        _get_vector_store()._client.heartbeat()
    except Exception as exc:
        log.warning("readiness_chroma_failed", error=str(exc))
        failures.append(f"chromadb: {exc}")

    # Redis ping
    try:
        from db.cache import get_redis

        redis = await get_redis()
        await redis.ping()
    except Exception as exc:
        log.warning("readiness_redis_failed", error=str(exc))
        failures.append(f"redis: {exc}")

    if failures:
        return JSONResponse(
            status_code=503,
            content={"status": "not_ready", "dependencies": failures},
        )
    return {"status": "ready"}


@router.get("/")
async def root():
    """Root endpoint — lightweight service metadata for discovery."""
    from api.main import APP_NAME, APP_VERSION

    return {
        "service": APP_NAME,
        "version": APP_VERSION,
        "docs": "/docs",
        "health": "/health",
        "ready": "/health/ready",
    }
