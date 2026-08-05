"""
Decision Agent
Receives all specialist agent outputs and decides what action to take.
This is the coordinator node — it combines all signals into one decision.
"""
from __future__ import annotations

import json
import time

import structlog
from langchain_core.messages import HumanMessage, SystemMessage

from agents.llm_factory import chat_with_fallback
from agents.models import DecisionAction, DecisionResult, SupportState, TicketPriority
from agents.prompts.system_prompts import DECISION_HUMAN, DECISION_SYSTEM
from config.settings import get_settings

log = structlog.get_logger(__name__)


def decision_agent(state: SupportState) -> SupportState:
    """
    Combines all agent outputs into a final action decision.
    Writes: state['decision_result']
    """
    start = time.perf_counter()
    settings = get_settings()

    try:
        intent_result = state.get("intent_result") or {}
        knowledge_result = state.get("knowledge_result") or {}
        priority_result = state.get("priority_result") or {}
        policy_result = state.get("policy_result") or {}
        customer_history = state.get("customer_history_result") or {}

        # Hard rules that bypass LLM
        priority_str = priority_result.get("priority", "medium")
        try:
            priority = TicketPriority(priority_str)
        except ValueError:
            priority = TicketPriority.MEDIUM

        # Immediate escalation for critical priority
        if priority == TicketPriority.CRITICAL:
            result = DecisionResult(
                action=DecisionAction.ESCALATE,
                reasoning="Critical priority ticket — immediate escalation required",
                confidence=1.0,
                assigned_team=_infer_team(state.get("category", "")),
            )
            return _emit(state, result, start)

        # Hard escalation if policy demands it
        if policy_result.get("escalation_required"):
            result = DecisionResult(
                action=DecisionAction.ESCALATE,
                reasoning="Policy mandates escalation for this case type",
                confidence=0.95,
                assigned_team=_infer_team(state.get("category", "")),
            )
            return _emit(state, result, start)

        # LLM decision for everything else
        messages = [
            SystemMessage(
                content=DECISION_SYSTEM.format(company_name=settings.company_name)
            ),
            HumanMessage(
                content=DECISION_HUMAN.format(
                    category=state.get("category", "unknown"),
                    priority=priority_str,
                    priority_score=priority_result.get("score", 50),
                    intent=intent_result.get("intent", ""),
                    sentiment=intent_result.get("sentiment", "neutral"),
                    required_action=intent_result.get("required_action", ""),
                    answer_found=knowledge_result.get("answer_found", False),
                    can_auto_resolve=policy_result.get("can_auto_resolve", False),
                    escalation_required=policy_result.get("escalation_required", False),
                    is_vip=customer_history.get("is_vip", False),
                    open_tickets=customer_history.get("open_tickets", 0),
                    constraints=", ".join(policy_result.get("constraints", [])),
                )
            ),
        ]

        response = chat_with_fallback(messages)
        raw = _clean_json(response)
        data = json.loads(raw)

        action_str = data.get("action", "human_review")
        try:
            action = DecisionAction(action_str)
        except ValueError:
            action = DecisionAction.HUMAN_REVIEW

        result = DecisionResult(
            action=action,
            reasoning=data.get("reasoning", ""),
            confidence=float(data.get("confidence", 0.5)),
            assigned_team=data.get("assigned_team"),
            follow_up_questions=data.get("follow_up_questions", []),
        )

        return _emit(state, result, start)

    except Exception as exc:
        log.error("decision_failed", error=str(exc), ticket_id=state.get("ticket_id"))
        default = DecisionResult(
            action=DecisionAction.HUMAN_REVIEW,
            reasoning=f"Decision agent error: {exc}",
            confidence=0.0,
        )
        return {
            **state,
            "decision_result": default.model_dump(),
            "agent_logs": state.get("agent_logs", [])
            + [{"agent": "decision", "error": str(exc)}],
        }


def _emit(state: SupportState, result: DecisionResult, start: float) -> SupportState:
    elapsed = (time.perf_counter() - start) * 1000
    log.info(
        "decision_done",
        ticket_id=state.get("ticket_id"),
        action=result.action.value,
        confidence=result.confidence,
        assigned_team=result.assigned_team,
        latency_ms=round(elapsed),
    )
    return {
        **state,
        "decision_result": result.model_dump(),
        "agent_logs": state.get("agent_logs", [])
        + [
            {
                "agent": "decision",
                "action": result.action.value,
                "confidence": result.confidence,
                "latency_ms": round(elapsed),
            }
        ],
    }


def _infer_team(category: str) -> str:
    mapping = {
        "billing": "billing",
        "refund": "billing",
        "technical": "engineering",
        "sales": "sales",
        "complaint": "management",
    }
    return mapping.get(category, "support")


def _clean_json(raw: str) -> str:
    raw = raw.strip()
    if raw.startswith("```"):
        parts = raw.split("```")
        raw = parts[1] if len(parts) > 1 else raw
        if raw.startswith("json"):
            raw = raw[4:]
    return raw.strip()
