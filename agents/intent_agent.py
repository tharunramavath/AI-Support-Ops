"""
Intent Agent
Extracts user intent, sentiment, required action, and key entities.
Runs in parallel with other specialist agents after the dispatcher.
"""
from __future__ import annotations

import json
import time

import structlog
from langchain_core.messages import HumanMessage, SystemMessage

from agents.llm_factory import chat_with_fallback
from agents.models import IntentResult, Sentiment, SupportState
from agents.prompts.system_prompts import INTENT_HUMAN, INTENT_SYSTEM

log = structlog.get_logger(__name__)


def intent_agent(state: SupportState) -> SupportState:
    """
    Analyses intent, sentiment, and entities.
    Writes: state['intent_result']
    """
    start = time.perf_counter()

    try:
        messages = [
            SystemMessage(content=INTENT_SYSTEM),
            HumanMessage(
                content=INTENT_HUMAN.format(
                    customer_name=state.get("customer_name", "Customer"),
                    customer_email=state.get("customer_email", "unknown"),
                    channel=state.get("channel", "unknown"),
                    category=state.get("category", "unknown"),
                    message=state.get("raw_message", ""),
                )
            ),
        ]

        response = chat_with_fallback(messages)
        raw = _clean_json(response)
        data = json.loads(raw)

        # Normalise sentiment
        sentiment_raw = data.get("sentiment", "neutral").lower()
        try:
            sentiment = Sentiment(sentiment_raw)
        except ValueError:
            sentiment = Sentiment.NEUTRAL

        result = IntentResult(
            intent=data.get("intent", ""),
            sentiment=sentiment,
            required_action=data.get("required_action", ""),
            confidence=float(data.get("confidence", 0.5)),
            key_entities=data.get("key_entities", []),
            is_urgent_language=bool(data.get("is_urgent_language", False)),
        )

        elapsed = (time.perf_counter() - start) * 1000
        log.info(
            "intent_done",
            ticket_id=state.get("ticket_id"),
            sentiment=sentiment,
            confidence=result.confidence,
            latency_ms=round(elapsed),
        )

        return {
            **state,
            "intent_result": result.model_dump(),
            "agent_logs": state.get("agent_logs", [])
            + [
                {
                    "agent": "intent",
                    "sentiment": sentiment.value,
                    "intent": result.intent,
                    "latency_ms": round(elapsed),
                }
            ],
        }

    except Exception as exc:
        log.error("intent_failed", error=str(exc), ticket_id=state.get("ticket_id"))
        default = IntentResult(
            intent="unknown",
            sentiment=Sentiment.NEUTRAL,
            required_action="manual_review",
            confidence=0.0,
        )
        return {
            **state,
            "intent_result": default.model_dump(),
            "agent_logs": state.get("agent_logs", [])
            + [{"agent": "intent", "error": str(exc)}],
        }


def _clean_json(raw: str) -> str:
    raw = raw.strip()
    if raw.startswith("```"):
        parts = raw.split("```")
        raw = parts[1] if len(parts) > 1 else raw
        if raw.startswith("json"):
            raw = raw[4:]
    return raw.strip()
