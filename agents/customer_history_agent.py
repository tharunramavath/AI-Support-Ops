"""
Customer History Agent
Queries the SQLite database for previous ticket history, subscription status,
and VIP flag. Returns structured CustomerHistoryResult.
"""
from __future__ import annotations

import time

import structlog
from langchain_core.messages import HumanMessage, SystemMessage

from agents.llm_factory import chat_with_fallback
from agents.models import CustomerHistoryResult, SupportState
from agents.prompts.system_prompts import CUSTOMER_HISTORY_HUMAN, CUSTOMER_HISTORY_SYSTEM
from agents.utils import clean_and_parse_json
from config.settings import get_settings
from db.database import fetch_customer_data_sync

log = structlog.get_logger(__name__)


def customer_history_agent(state: SupportState) -> SupportState:
    """
    Looks up customer history and synthesises account health.
    Writes: state['customer_history_result']
    """
    start = time.perf_counter()
    customer_email = state.get("customer_email", "")

    try:
        db_data = fetch_customer_data_sync(customer_email)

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
        llm_data = clean_and_parse_json(response)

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



