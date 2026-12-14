"""
Company rules, applied in code.

The LLM reads and describes messages. What happens to a ticket is decided here,
from config/policies.yaml, so it is predictable and testable.
"""
from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

import structlog
import yaml

from agents.models import DecisionAction, SupportState

log = structlog.get_logger(__name__)

POLICY_FILE = Path(__file__).resolve().parent.parent / "config" / "policies.yaml"
_LEVELS = ["low", "medium", "high", "critical"]

# Backstop for the classifier: these phrases raise a flag even if the LLM misses it
# or is talked out of it by the message.
_RISK_PATTERNS = {
    "security_incident": r"hacked|unauthori[sz]ed (access|login)|account.{0,20}compromised",
    "data_breach": r"data (breach|leak)",
    "payment_fraud": r"fraud|stolen (card|credit)",
    "legal_threat": r"lawyer|attorney|lawsuit|legal action|sue (you|your)",
    "media_inquiry": r"journalist|press inquiry|reporter",
}


@lru_cache(maxsize=1)
def load_policies() -> dict:
    with open(POLICY_FILE, encoding="utf-8") as f:
        return yaml.safe_load(f)


def detect_risk_flags(message: str, llm_flags: list[str]) -> list[str]:
    found = {f for f, p in _RISK_PATTERNS.items() if re.search(p, message, re.IGNORECASE)}
    return sorted(found | set(llm_flags))


def needs_escalation(flags: list[str]) -> bool:
    try:
        always = load_policies()["escalation_policy"]["always_escalate"]
    except Exception:
        return bool(flags)  # without the policy file, any flag escalates
    return bool(set(flags) & set(always))


def score_priority(
    proposed: str, category: str, sentiment: str, is_vip: bool, flags: list[str]
) -> tuple[str, list[str]]:
    """Raise the model's proposed priority where business rules require it."""
    level = _LEVELS.index(proposed) if proposed in _LEVELS else 1
    reasons = [f"classifier: {proposed}"]

    def raise_to(minimum: str, why: str) -> None:
        nonlocal level
        if _LEVELS.index(minimum) > level:
            level = _LEVELS.index(minimum)
            reasons.append(why)

    if needs_escalation(flags):
        raise_to("critical", f"risk: {', '.join(flags)}")
    if category in ("billing", "refund"):
        raise_to("medium", "money is involved")
    if sentiment == "angry":
        raise_to("high", "customer is angry")
    if is_vip and sentiment in ("angry", "negative"):
        raise_to(_LEVELS[min(level + 1, 2)], "unhappy VIP")
    return _LEVELS[level], reasons


def refund_eligibility(days_since_purchase: int, is_vip: bool) -> str:
    rules = load_policies()["refund_policy"]
    prefix = "vip_" if is_vip else ""
    full = rules[f"{prefix}full_refund_days"]
    partial = rules[f"{prefix}partial_refund_days"]
    if days_since_purchase <= full:
        return f"Eligible for a full refund (within {full} days). A person must process it."
    if days_since_purchase <= partial:
        percent = rules["partial_refund_percentage"]
        return (
            f"Eligible for a {percent}% refund (within {partial} days). A person must process it."
        )
    return f"Outside the {partial} day refund window."


def auto_reply_blockers(state: SupportState) -> list[str]:
    """
    Reasons this ticket must not be answered without a person.

    Empty means every check passed. Anything missing or unreadable blocks.
    """
    try:
        rules = load_policies()["auto_resolution_policy"]
        categories = list(rules["allowed_categories"])
        priorities = list(rules["allowed_priorities"])
        min_confidence = float(rules["min_knowledge_confidence"])
        forbidden = set(rules.get("forbidden_actions", []))
    except Exception as exc:
        log.error("auto_resolution_policy_unavailable", error=str(exc))
        return ["auto-resolution policy could not be loaded"]

    triage = state.get("triage") or {}
    knowledge = state.get("knowledge_result") or {}
    priority = (state.get("priority_result") or {}).get("priority")
    blockers = []

    if state.get("category") not in categories:
        blockers.append(f"category '{state.get('category')}' is not auto-resolvable")
    if priority not in priorities:
        blockers.append(f"priority '{priority}' is not auto-resolvable")
    if triage.get("risk_flags"):
        blockers.append(f"risk flags: {', '.join(triage['risk_flags'])}")
    actions = set(triage.get("requested_actions", []))
    if "refund" in actions:
        actions.add("large_refund")  # the amount is unverified, so assume large
    if actions & forbidden:
        blockers.append(f"asks for a restricted action: {', '.join(sorted(actions & forbidden))}")
    if not knowledge.get("answer_found"):
        blockers.append("no knowledge base answer")
    elif (knowledge.get("confidence") or 0.0) < min_confidence:
        blockers.append(f"retrieval confidence is below {min_confidence}")
    if not knowledge.get("citations_verified"):
        blockers.append("citations could not be verified")
    elif not knowledge.get("grounded"):
        blockers.append("the documentation does not fully support the reply")
    failed = sorted({e["agent"] for e in state.get("agent_logs", []) if "error" in e})
    if failed:
        blockers.append(f"steps failed: {', '.join(failed)}")
    return blockers


def decide(state: SupportState) -> tuple[DecisionAction, str, str | None]:
    """Return (action, reasoning, assigned team)."""
    triage = state.get("triage") or {}
    flags = triage.get("risk_flags", [])
    category = state.get("category", "unknown")
    priority = (state.get("priority_result") or {}).get("priority")
    team = {
        "billing": "billing", "refund": "billing", "technical": "engineering",
        "sales": "sales", "complaint": "management",
    }.get(category, "support")

    if needs_escalation(flags) or priority == "critical":
        why = ", ".join(flags) or "critical priority"
        return DecisionAction.ESCALATE, f"Escalated: {why}", team
    if set(flags) & {"api_outage", "data_corruption", "confirmed_bug"}:
        return DecisionAction.ASSIGN_ENGINEER, f"Engineering issue: {', '.join(flags)}", "engineering"
    if (state.get("draft") or {}).get("missing_information"):
        return DecisionAction.ASK_MORE_INFO, "More information is needed from the customer", None

    blockers = auto_reply_blockers(state)
    if blockers:
        return DecisionAction.HUMAN_REVIEW, "Needs review: " + "; ".join(blockers), team
    return DecisionAction.AUTO_REPLY, "All auto-reply checks passed", None
