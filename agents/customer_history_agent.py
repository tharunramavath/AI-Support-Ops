"""
Customer History Agent
Queries the SQLite database for previous ticket history, subscription status,
and VIP flag. Returns structured CustomerHistoryResult.
"""
from __future__ import annotations

import json
import time
from functools import lru_cache

import structlog
from langchain_core.messages import HumanMessage, SystemMessage
from sqlalchemy import create_engine, text

from agents.llm_factory import chat_with_fallback
from agents.models import CustomerHistoryResult, SupportState
from agents.prompts.system_prompts import CUSTOMER_HISTORY_HUMAN, CUSTOMER_HISTORY_SYSTEM
from config.settings import get_settings

log = structlog.get_logger(__name__)


@lru_cache(maxsize=1)
def _get_sync_engine():
    """
    Build a single reusable synchronous engine.

    Uses a synchronous engine because LangGraph nodes run in worker threads
    (not inside the asyncio event loop). The async SQLAlchemy URL is mapped to
    its synchronous driver equivalent. Cached so we don't create a new engine
    (and connection pool) on every ticket.
    """
    settings = get_settings()
    db_url = settings.database_url.replace("+aiosqlite", "").replace("+asyncpg", "+psycopg2")
    return create_engine(db_url, connect_args={"check_same_thread": False})


def _fetch_customer_data(customer_email: str) -> dict:
    """
    Fetch customer data from SQLite synchronously.
    Returns a dict with ticket history and account metadata.
    """
    engine = _get_sync_engine()

    data = {
        "customer_id": None,
        "is_vip": False,
        "total_tickets": 0,
        "open_tickets": 0,
        "previous_issues": [],
        "subscription_tier": None,
        "lifetime_value": None,
    }

    try:
        with engine.connect() as conn:
            # Customer record
            row = conn.execute(
                text(
                    "SELECT id, is_vip, subscription_tier, lifetime_value "
                    "FROM customers WHERE email = :email"
                ),
                {"email": customer_email},
            ).fetchone()

            if row:
                data["customer_id"] = str(row[0])
                data["is_vip"] = bool(row[1])
                data["subscription_tier"] = row[2]
                data["lifetime_value"] = row[3]

                # Ticket history
                ticket_rows = conn.execute(
                    text(
                        "SELECT status, category, created_at "
                        "FROM tickets WHERE customer_email = :email "
                        "ORDER BY created_at DESC LIMIT 20"
                    ),
                    {"email": customer_email},
                ).fetchall()

                data["total_tickets"] = len(ticket_rows)
                data["open_tickets"] = sum(
                    1
                    for r in ticket_rows
                    if r[0] not in ("closed", "sent")
                )
                data["previous_issues"] = list(
                    {r[1] for r in ticket_rows if r[1]}
                )[:10]

    except Exception as exc:
        log.warning("customer_db_lookup_failed", email=customer_email, error=str(exc))

    return data


def customer_history_agent(state: SupportState) -> SupportState:
    """
    Looks up customer history and synthesises account health.
    Writes: state['customer_history_result']
    """
    start = time.perf_counter()
    customer_email = state.get("customer_email", "")

    try:
        db_data = _fetch_customer_data(customer_email)

        # LLM to summarise account health
        messages = [
            SystemMessage(content=CUSTOMER_HISTORY_SYSTEM),
            HumanMessage(
                content=CUSTOMER_HISTORY_HUMAN.format(
                    customer_email=customer_email,
                    ticket_count=db_data["total_tickets"],
                    open_tickets=db_data["open_tickets"],
                    issues=", ".join(db_data["previous_issues"]) or "none",
                    subscription=db_data["subscription_tier"] or "unknown",
                    is_vip=db_data["is_vip"],
                )
            ),
        ]

        response = chat_with_fallback(messages)
        raw = _clean_json(response)
        llm_data = json.loads(raw)

        result = CustomerHistoryResult(
            customer_id=db_data["customer_id"],
            is_vip=db_data["is_vip"],
            total_tickets=db_data["total_tickets"],
            open_tickets=db_data["open_tickets"],
            previous_issues=db_data["previous_issues"],
            subscription_tier=db_data["subscription_tier"],
            account_health=llm_data.get("account_health", "unknown"),
            lifetime_value=db_data["lifetime_value"],
        )

        elapsed = (time.perf_counter() - start) * 1000
        log.info(
            "customer_history_done",
            ticket_id=state.get("ticket_id"),
            is_vip=result.is_vip,
            total_tickets=result.total_tickets,
            account_health=result.account_health,
            latency_ms=round(elapsed),
        )

        return {
            **state,
            "customer_history_result": result.model_dump(),
            "agent_logs": state.get("agent_logs", [])
            + [
                {
                    "agent": "customer_history",
                    "is_vip": result.is_vip,
                    "account_health": result.account_health,
                    "latency_ms": round(elapsed),
                }
            ],
        }

    except Exception as exc:
        log.error(
            "customer_history_failed",
            error=str(exc),
            ticket_id=state.get("ticket_id"),
        )
        default = CustomerHistoryResult()
        return {
            **state,
            "customer_history_result": default.model_dump(),
            "agent_logs": state.get("agent_logs", [])
            + [{"agent": "customer_history", "error": str(exc)}],
        }


def _clean_json(raw: str) -> str:
    raw = raw.strip()
    if raw.startswith("```"):
        parts = raw.split("```")
        raw = parts[1] if len(parts) > 1 else raw
        if raw.startswith("json"):
            raw = raw[4:]
    return raw.strip()
