"""
Response Agent
Generates the final customer-facing response based on all agent outputs.
Tone, channel, and content are all dynamically adjusted.
"""
from __future__ import annotations

import json
import time

import structlog
from langchain_core.messages import HumanMessage, SystemMessage

from agents.llm_factory import chat_with_fallback
from agents.models import (
    ChannelSource,
    DecisionAction,
    ResponseResult,
    SupportState,
)
from agents.prompts.system_prompts import RESPONSE_HUMAN, RESPONSE_SYSTEM
from config.settings import get_settings

log = structlog.get_logger(__name__)


def response_agent(state: SupportState) -> SupportState:
    """
    Writes the customer response.
    Writes: state['response_result']
    """
    start = time.perf_counter()
    settings = get_settings()

    try:
        decision_result = state.get("decision_result") or {}
        intent_result = state.get("intent_result") or {}
        knowledge_result = state.get("knowledge_result") or {}
        policy_result = state.get("policy_result") or {}
        priority_result = state.get("priority_result") or {}
        customer_history = state.get("customer_history_result") or {}

        action_str = decision_result.get("action", "human_review")
        channel_str = state.get("channel", "api")

        # Determine tone based on priority and sentiment
        sentiment = intent_result.get("sentiment", "neutral")
        priority_str = priority_result.get("priority", "medium")
        tone = _pick_tone(sentiment, priority_str)

        # Determine if approval is required
        try:
            action = DecisionAction(action_str)
        except ValueError:
            action = DecisionAction.HUMAN_REVIEW

        requires_approval = action not in (DecisionAction.AUTO_REPLY,)

        messages = [
            SystemMessage(
                content=RESPONSE_SYSTEM.format(
                    company_name=settings.company_name,
                    channel=channel_str,
                    tone=tone,
                )
            ),
            HumanMessage(
                content=RESPONSE_HUMAN.format(
                    customer_name=state.get("customer_name", "Valued Customer"),
                    channel=channel_str,
                    category=state.get("category", "unknown"),
                    priority=priority_str,
                    action=action_str,
                    intent=intent_result.get("intent", ""),
                    answer_summary=knowledge_result.get("answer_summary", ""),
                    policy_summary=policy_result.get("policy_summary", ""),
                    follow_up_questions=", ".join(
                        decision_result.get("follow_up_questions", [])
                    ),
                    sentiment=sentiment,
                    is_vip=customer_history.get("is_vip", False),
                    message=state.get("raw_message", ""),
                )
            ),
        ]

        response = chat_with_fallback(messages)
        raw = _clean_json(response)
        data = json.loads(raw)

        try:
            channel = ChannelSource(channel_str)
        except ValueError:
            channel = ChannelSource.API

        result = ResponseResult(
            subject=data.get("subject", ""),
            body=data.get("body", ""),
            channel=channel,
            tone=data.get("tone", tone),
            requires_human_approval=requires_approval,
        )

        elapsed = (time.perf_counter() - start) * 1000
        log.info(
            "response_done",
            ticket_id=state.get("ticket_id"),
            channel=channel.value,
            requires_approval=requires_approval,
            body_length=len(result.body),
            latency_ms=round(elapsed),
        )

        return {
            **state,
            "response_result": result.model_dump(),
            "status": "waiting_approval" if requires_approval else "approved",
            "agent_logs": state.get("agent_logs", [])
            + [
                {
                    "agent": "response",
                    "channel": channel.value,
                    "requires_approval": requires_approval,
                    "latency_ms": round(elapsed),
                }
            ],
        }

    except Exception as exc:
        log.error("response_failed", error=str(exc), ticket_id=state.get("ticket_id"))
        fallback = ResponseResult(
            body=(
                f"Thank you for contacting {settings.company_name} support. "
                "We've received your request and a team member will follow up shortly."
            ),
            channel=ChannelSource.API,
            requires_human_approval=True,
        )
        return {
            **state,
            "response_result": fallback.model_dump(),
            "status": "waiting_approval",
            "agent_logs": state.get("agent_logs", [])
            + [{"agent": "response", "error": str(exc)}],
        }


def _pick_tone(sentiment: str, priority: str) -> str:
    if sentiment in ("angry",):
        return "empathetic"
    if priority in ("critical", "high"):
        return "professional"
    if sentiment == "positive":
        return "friendly"
    return "professional"


def _clean_json(raw: str) -> str:
    raw = raw.strip()
    if raw.startswith("```"):
        parts = raw.split("```")
        raw = parts[1] if len(parts) > 1 else raw
        if raw.startswith("json"):
            raw = raw[4:]
    return raw.strip()
