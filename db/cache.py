"""
Redis cache layer.
Used for:
- Ticket state caching (so the UI can poll without hammering the DB)
- Deduplication (same email + message within 5 min → same ticket)
- Rate limiting inbound requests per customer email
"""
from __future__ import annotations

import hashlib
import json
from typing import Any, Optional

import structlog
import redis.asyncio as aioredis

from config.settings import get_settings

log = structlog.get_logger(__name__)

_redis_client: Optional[aioredis.Redis] = None


async def get_redis() -> aioredis.Redis:
    global _redis_client
    if _redis_client is None:
        settings = get_settings()
        _redis_client = aioredis.from_url(
            settings.redis_url,
            encoding="utf-8",
            decode_responses=True,
            socket_connect_timeout=3,
        )
    return _redis_client


async def cache_ticket_state(ticket_id: str, state: dict[str, Any]) -> None:
    """Cache ticket state for fast polling by the UI."""
    try:
        redis = await get_redis()
        settings = get_settings()
        serialisable = _make_serialisable(state)
        await redis.setex(
            f"ticket:{ticket_id}",
            settings.redis_ttl_seconds,
            json.dumps(serialisable),
        )
    except Exception as exc:
        log.warning("cache_write_failed", ticket_id=ticket_id, error=str(exc))


async def get_ticket_state(ticket_id: str) -> Optional[dict[str, Any]]:
    """Retrieve cached ticket state."""
    try:
        redis = await get_redis()
        raw = await redis.get(f"ticket:{ticket_id}")
        return json.loads(raw) if raw else None
    except Exception as exc:
        log.warning("cache_read_failed", ticket_id=ticket_id, error=str(exc))
        return None


async def is_duplicate_ticket(
    customer_email: str, message: str, window_seconds: int = 300
) -> Optional[str]:
    """
    Returns existing ticket_id if this looks like a duplicate submission.
    Uses a hash of email + first 200 chars of message.
    """
    try:
        redis = await get_redis()
        key = hashlib.md5(
            f"{customer_email}:{message[:200]}".encode()
        ).hexdigest()
        existing = await redis.get(f"dedup:{key}")
        return existing  # ticket_id string or None
    except Exception:
        return None


async def register_ticket_hash(
    customer_email: str, message: str, ticket_id: str, window_seconds: int = 300
) -> None:
    """Register a ticket hash to prevent duplicates."""
    try:
        redis = await get_redis()
        key = hashlib.md5(
            f"{customer_email}:{message[:200]}".encode()
        ).hexdigest()
        await redis.setex(f"dedup:{key}", window_seconds, ticket_id)
    except Exception as exc:
        log.warning("dedup_register_failed", error=str(exc))


async def check_rate_limit(
    customer_email: str, max_per_hour: int = 20
) -> tuple[bool, int]:
    """
    Returns (is_allowed, current_count).
    Enforces max_per_hour tickets per customer per hour.
    """
    try:
        redis = await get_redis()
        key = f"ratelimit:{customer_email}"
        current = await redis.incr(key)
        if current == 1:
            await redis.expire(key, 3600)
        return (current <= max_per_hour, current)
    except Exception:
        return (True, 0)  # Fail open if Redis is unavailable


def _make_serialisable(obj: Any) -> Any:
    """Recursively convert non-JSON-serialisable objects."""
    if isinstance(obj, dict):
        return {k: _make_serialisable(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_make_serialisable(i) for i in obj]
    if hasattr(obj, "value"):  # Enum
        return obj.value
    if hasattr(obj, "isoformat"):  # datetime
        return obj.isoformat()
    return obj
