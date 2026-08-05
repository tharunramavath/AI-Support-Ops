"""
Policy Agent
Loads company policies from YAML config and checks what rules apply
to the current support case.
"""
from __future__ import annotations

import json
import time
from functools import lru_cache
from pathlib import Path

import structlog
import yaml
from langchain_core.messages import HumanMessage, SystemMessage

from agents.llm_factory import chat_with_fallback
from agents.models import PolicyResult, SupportState
from agents.prompts.system_prompts import POLICY_HUMAN, POLICY_SYSTEM
from config.settings import get_settings

log = structlog.get_logger(__name__)

DEFAULT_POLICIES = """
Refund Policy:
- Full refunds within 30 days of purchase, no questions asked
- Partial refunds (50%) between 30-90 days
- No refunds after 90 days unless product is defective
- VIP customers: extend refund window to 60 days full, 120 days partial

SLA Policy:
- Critical issues must be responded to within 1 hour
- High priority within 4 hours
- Medium priority within 24 hours
- Low priority within 72 hours

Escalation Policy:
- All security incidents must be escalated to security team immediately
- Payment fraud must be escalated to billing team + management
- Legal threats must be routed to legal team, do NOT respond directly
- Media/press inquiries must be escalated to PR team

Auto-Resolution Policy:
- Only low and medium priority tickets may be auto-resolved
- Knowledge base answer must have confidence > 0.7
- Cannot auto-resolve refund requests over $500
- Cannot auto-resolve account deletion requests
- Cannot auto-resolve security-related tickets
"""


@lru_cache(maxsize=1)
def _load_policies() -> str:
    """
    Load policies from YAML file or return defaults.

    The path is resolved relative to this file (not CWD) so the agent works
    regardless of where the process is launched from.
    """
    # Resolve config/policies.yaml relative to the repo root, which is the
    # parent of the agents/ package directory.
    policy_file = Path(__file__).resolve().parent.parent / "config" / "policies.yaml"
    if policy_file.exists():
        try:
            with open(policy_file) as f:
                data = yaml.safe_load(f)
            return yaml.dump(data, default_flow_style=False)
        except Exception as exc:
            log.warning("policy_file_load_failed", error=str(exc))
    return DEFAULT_POLICIES


def policy_agent(state: SupportState) -> SupportState:
    """
    Checks applicable policies for the current case.
    Writes: state['policy_result']
    """
    start = time.perf_counter()
    settings = get_settings()

    try:
        policies = _load_policies()
        intent_result = state.get("intent_result") or {}
        priority_result = state.get("priority_result") or {}
        customer_history = state.get("customer_history_result") or {}

        messages = [
            SystemMessage(
                content=POLICY_SYSTEM.format(
                    company_name=settings.company_name,
                    policies=policies,
                )
            ),
            HumanMessage(
                content=POLICY_HUMAN.format(
                    category=state.get("category", "unknown"),
                    priority=priority_result.get("priority", "medium"),
                    intent=intent_result.get("intent", ""),
                    required_action=intent_result.get("required_action", ""),
                    total_tickets=customer_history.get("total_tickets", 0),
                    is_vip=customer_history.get("is_vip", False),
                )
            ),
        ]

        response = chat_with_fallback(messages)
        raw = _clean_json(response)
        data = json.loads(raw)

        result = PolicyResult(
            applicable_policies=data.get("applicable_policies", []),
            policy_summary=data.get("policy_summary", ""),
            constraints=data.get("constraints", []),
            can_auto_resolve=bool(data.get("can_auto_resolve", False)),
            escalation_required=bool(data.get("escalation_required", False)),
        )

        elapsed = (time.perf_counter() - start) * 1000
        log.info(
            "policy_done",
            ticket_id=state.get("ticket_id"),
            can_auto_resolve=result.can_auto_resolve,
            escalation_required=result.escalation_required,
            latency_ms=round(elapsed),
        )

        return {
            **state,
            "policy_result": result.model_dump(),
            "agent_logs": state.get("agent_logs", [])
            + [
                {
                    "agent": "policy",
                    "can_auto_resolve": result.can_auto_resolve,
                    "escalation_required": result.escalation_required,
                    "latency_ms": round(elapsed),
                }
            ],
        }

    except Exception as exc:
        log.error("policy_failed", error=str(exc), ticket_id=state.get("ticket_id"))
        default = PolicyResult(
            policy_summary="Policy check failed; routing to human review",
            can_auto_resolve=False,
            escalation_required=False,
        )
        return {
            **state,
            "policy_result": default.model_dump(),
            "agent_logs": state.get("agent_logs", [])
            + [{"agent": "policy", "error": str(exc)}],
        }


def _clean_json(raw: str) -> str:
    raw = raw.strip()
    if raw.startswith("```"):
        parts = raw.split("```")
        raw = parts[1] if len(parts) > 1 else raw
        if raw.startswith("json"):
            raw = raw[4:]
    return raw.strip()
