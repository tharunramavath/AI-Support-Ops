"""
Dispatcher Agent
Reads the incoming message and classifies it into a support category.
This is always the first node in the graph.
"""
from __future__ import annotations

import json
import time

import structlog
from langchain_core.messages import HumanMessage, SystemMessage

from agents.llm_factory import chat_with_fallback
from agents.models import SupportState, TicketCategory
from agents.prompts.system_prompts import DISPATCHER_HUMAN, DISPATCHER_SYSTEM
from config.settings import get_settings

log = structlog.get_logger(__name__)


def dispatcher_agent(state: SupportState) -> SupportState:
    """
    Classifies the ticket category.
    Writes: state['category'], appends to state['agent_logs']
    """
    start = time.perf_counter()
    settings = get_settings()

    try:
        messages = [
            SystemMessage(
                content=DISPATCHER_SYSTEM.format(company_name=settings.company_name)
            ),
            HumanMessage(
                content=DISPATCHER_HUMAN.format(
                    customer_email=state.get("customer_email", "unknown"),
                    message=state.get("raw_message", ""),
                )
            ),
        ]

        response = chat_with_fallback(messages)
        raw = response.strip()

        # Strip markdown code fences if model wraps JSON
        if raw.startswith("```"):
            raw = raw.split("```")[1]
            if raw.startswith("json"):
                raw = raw[4:]
        raw = raw.strip()

        data = json.loads(raw)
        category = data.get("category", "unknown")

        # Validate category
        valid = {c.value for c in TicketCategory}
        if category not in valid:
            category = TicketCategory.UNKNOWN.value

        elapsed = (time.perf_counter() - start) * 1000
        log.info(
            "dispatcher_done",
            ticket_id=state.get("ticket_id"),
            category=category,
            confidence=data.get("confidence"),
            latency_ms=round(elapsed),
        )

        return {
            **state,
            "category": category,
            "agent_logs": state.get("agent_logs", [])
            + [
                {
                    "agent": "dispatcher",
                    "category": category,
                    "confidence": data.get("confidence"),
                    "reasoning": data.get("reasoning"),
                    "latency_ms": round(elapsed),
                }
            ],
        }

    except Exception as exc:
        log.error("dispatcher_failed", error=str(exc), ticket_id=state.get("ticket_id"))
        return {
            **state,
            "category": TicketCategory.UNKNOWN.value,
            "error": f"Dispatcher failed: {exc}",
            "agent_logs": state.get("agent_logs", [])
            + [{"agent": "dispatcher", "error": str(exc)}],
        }
