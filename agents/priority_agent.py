"""
Priority Agent
Scores tickets from 0-100 and maps to Low/Medium/High/Critical.
Uses both rule-based signals and LLM judgement.
"""
from __future__ import annotations

import json
import time

import structlog
from langchain_core.messages import HumanMessage, SystemMessage

from agents.llm_factory import chat_with_fallback
from agents.models import PriorityResult, SupportState, TicketPriority
from agents.prompts.system_prompts import PRIORITY_HUMAN, PRIORITY_SYSTEM
from config.settings import get_settings

log = structlog.get_logger(__name__)


def priority_agent(state: SupportState) -> SupportState:
    """
    Determines ticket priority and SLA deadline.
    Writes: state['priority_result']
    """
    start = time.perf_counter()
    settings = get_settings()

    try:
        intent_result = state.get("intent_result") or {}
        customer_history = state.get("customer_history_result") or {}

        messages = [
            SystemMessage(
                content=PRIORITY_SYSTEM.format(
                    company_name=settings.company_name,
                    sla_critical=settings.company_sla_hours_critical,
                    sla_high=settings.company_sla_hours_high,
                    sla_medium=settings.company_sla_hours_medium,
                    sla_low=settings.company_sla_hours_low,
                )
            ),
            HumanMessage(
                content=PRIORITY_HUMAN.format(
                    category=state.get("category", "unknown"),
                    sentiment=intent_result.get("sentiment", "neutral"),
                    is_urgent=intent_result.get("is_urgent_language", False),
                    is_vip=customer_history.get("is_vip", False),
                    open_tickets=customer_history.get("open_tickets", 0),
                    entities=", ".join(intent_result.get("key_entities", [])),
                    message=state.get("raw_message", ""),
                )
            ),
        ]

        response = chat_with_fallback(messages)
        raw = _clean_json(response)
        data = json.loads(raw)

        priority_str = data.get("priority", "medium")
        try:
            priority = TicketPriority(priority_str)
        except ValueError:
            priority = TicketPriority.MEDIUM

        # Map priority to SLA hours
        sla_map = {
            TicketPriority.CRITICAL: settings.company_sla_hours_critical,
            TicketPriority.HIGH: settings.company_sla_hours_high,
            TicketPriority.MEDIUM: settings.company_sla_hours_medium,
            TicketPriority.LOW: settings.company_sla_hours_low,
        }

        result = PriorityResult(
            priority=priority,
            score=int(data.get("score", 50)),
            reasons=data.get("reasons", []),
            sla_hours=sla_map[priority],
        )

        elapsed = (time.perf_counter() - start) * 1000
        log.info(
            "priority_done",
            ticket_id=state.get("ticket_id"),
            priority=priority.value,
            score=result.score,
            latency_ms=round(elapsed),
        )

        return {
            **state,
            "priority_result": result.model_dump(),
            "agent_logs": state.get("agent_logs", [])
            + [
                {
                    "agent": "priority",
                    "priority": priority.value,
                    "score": result.score,
                    "latency_ms": round(elapsed),
                }
            ],
        }

    except Exception as exc:
        log.error("priority_failed", error=str(exc), ticket_id=state.get("ticket_id"))
        settings = get_settings()
        default = PriorityResult(
            priority=TicketPriority.MEDIUM,
            score=50,
            reasons=["Default due to processing error"],
            sla_hours=settings.company_sla_hours_medium,
        )
        return {
            **state,
            "priority_result": default.model_dump(),
            "agent_logs": state.get("agent_logs", [])
            + [{"agent": "priority", "error": str(exc)}],
        }


def _clean_json(raw: str) -> str:
    raw = raw.strip()
    if raw.startswith("```"):
        parts = raw.split("```")
        raw = parts[1] if len(parts) > 1 else raw
        if raw.startswith("json"):
            raw = raw[4:]
    return raw.strip()
