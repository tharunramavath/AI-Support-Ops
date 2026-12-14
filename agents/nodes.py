"""
Graph nodes. Each returns only the keys it changes.

Two nodes are LLM agents (triage, resolve). The rest are ordinary code.
"""
from __future__ import annotations

import structlog
from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import tool

from agents import citations, llm, policy
from agents.models import GroundingCheck, SupportState, Triage, submit_reply
from agents.prompts.system_prompts import GROUNDING_SYSTEM, RESOLVE_SYSTEM, TRIAGE_SYSTEM
from config.settings import get_settings
from db.database import fetch_customer_data_sync
from retrieval.search import search

log = structlog.get_logger(__name__)

MAX_AGENT_STEPS = 3
_HISTORY_TURNS = 6


def _log(state: SupportState, agent: str, **details) -> list[dict]:
    return state.get("agent_logs", []) + [{"agent": agent, **details}]


def _conversation(state: SupportState) -> str:
    turns = state.get("history", [])[-_HISTORY_TURNS:]
    earlier = "\n".join(f"{t['role']}: {t['content'][:600]}" for t in turns)
    latest = state.get("raw_message", "")[:4000]
    return (
        f"<earlier_messages>\n{earlier or '(none)'}\n</earlier_messages>\n"
        f"<latest_message>\n{latest}\n</latest_message>"
    )


def load_context(state: SupportState) -> dict:
    """Customer account and past tickets, from the database."""
    data = fetch_customer_data_sync(
        state.get("customer_email", ""), exclude_ticket_id=state.get("ticket_id")
    )
    if data["open_tickets"] >= 3:
        data["account_health"] = "at_risk"
    else:
        data["account_health"] = "good" if data["customer_id"] else "unknown"
    return {
        "customer_history_result": data,
        "agent_logs": _log(state, "context", is_vip=data["is_vip"],
                           previous_tickets=data["total_tickets"]),
    }


def triage(state: SupportState) -> dict:
    """LLM agent: classify the message. Rules then adjust flags and priority."""
    message = state.get("raw_message", "")
    customer = state.get("customer_history_result") or {}
    error = None
    try:
        result = llm.structured(
            Triage,
            [
                SystemMessage(content=TRIAGE_SYSTEM.format(
                    company_name=get_settings().company_name)),
                HumanMessage(content=_conversation(state)),
            ],
        ).model_dump()
    except Exception as exc:
        log.error("triage_failed", error=str(exc))
        error = str(exc)[:200]
        result = {
            "category": "unknown", "priority": "medium", "sentiment": "neutral",
            "intent": "", "risk_flags": [], "requested_actions": [],
            "search_query": message[:500],
        }

    result["risk_flags"] = policy.detect_risk_flags(message, result["risk_flags"])
    level, reasons = policy.score_priority(
        result["priority"], result["category"], result["sentiment"],
        customer.get("is_vip", False), result["risk_flags"],
    )
    s = get_settings()
    details = {"category": result["category"], "priority": level,
               "risk_flags": result["risk_flags"]}
    if error:
        details["error"] = error
    return {
        "triage": result,
        "category": result["category"],
        "intent_result": {"intent": result["intent"], "sentiment": result["sentiment"]},
        "priority_result": {
            "priority": level, "reasons": reasons,
            "sla_hours": getattr(s, f"company_sla_hours_{level}"),
        },
        "agent_logs": _log(state, "triage", **details),
    }


def route_after_triage(state: SupportState) -> str:
    """Risky tickets skip drafting: a person must handle them anyway."""
    flags = (state.get("triage") or {}).get("risk_flags", [])
    critical = (state.get("priority_result") or {}).get("priority") == "critical"
    return "finalize" if policy.needs_escalation(flags) or critical else "retrieve"


def retrieve(state: SupportState) -> dict:
    query = (state.get("triage") or {}).get("search_query") or state.get("raw_message", "")
    try:
        passages = [c.as_dict() for c in search(query)]
        details = {"query": query, "passages": [p["title"] for p in passages]}
    except Exception as exc:
        log.error("retrieval_failed", error=str(exc))
        passages, details = [], {"error": str(exc)[:200]}
    return {"passages": passages, "agent_logs": _log(state, "retrieval", **details)}


def _format_passages(passages: list[dict]) -> str:
    return "\n\n".join(f"[id: {p['id']}]\n{p['content']}" for p in passages) or "(none found)"


def _build_tools(state: SupportState, passages: list[dict]) -> dict:
    """Tools are bound to this ticket, so the model cannot ask about another customer."""
    customer = state.get("customer_history_result") or {}

    @tool
    def search_knowledge_base(query: str) -> str:
        """Search the documentation again with a different query."""
        known = {p["id"] for p in passages}
        found = [c.as_dict() for c in search(query, k=3) if c.id not in known]
        passages.extend(found)
        return _format_passages(found)

    @tool
    def check_refund_eligibility(days_since_purchase: int) -> str:
        """Apply the refund policy to a purchase made this many days ago."""
        return policy.refund_eligibility(days_since_purchase, customer.get("is_vip", False))

    @tool
    def get_account_summary() -> str:
        """This customer's plan and past ticket categories."""
        return (
            f"plan: {customer.get('subscription_tier') or 'unknown'}; "
            f"previous tickets: {customer.get('total_tickets', 0)}; "
            f"topics: {', '.join(customer.get('previous_issues', [])) or 'none'}"
        )

    return {t.name: t for t in (search_knowledge_base, check_refund_eligibility,
                                get_account_summary)}


def resolve(state: SupportState) -> dict:
    """LLM agent: draft a cited reply, calling tools when it needs them."""
    passages = list(state.get("passages", []))
    tools = _build_tools(state, passages)
    sentiment = (state.get("triage") or {}).get("sentiment", "neutral")
    tone = "empathetic" if sentiment in ("angry", "negative") else "friendly and professional"
    messages = [
        SystemMessage(content=RESOLVE_SYSTEM.format(
            company_name=get_settings().company_name, tone=tone)),
        HumanMessage(content=(
            f"Customer name: {state.get('customer_name') or 'unknown'}\n"
            f"{_conversation(state)}\n\n<passages>\n{_format_passages(passages)}\n</passages>"
        )),
    ]
    used: list[str] = []
    outputs: list[str] = []

    try:
        for step in range(MAX_AGENT_STEPS):
            last = step == MAX_AGENT_STEPS - 1
            response = llm.call_tools(
                messages,
                [submit_reply] if last else [*tools.values(), submit_reply],
            )
            messages.append(response)
            final = next(
                (c for c in response.tool_calls if c["name"] == submit_reply.__name__), None
            )
            if final:
                draft = submit_reply.model_validate(final["args"]).model_dump()
                return {
                    "draft": draft, "passages": passages, "tool_outputs": outputs,
                    "agent_logs": _log(state, "resolution", tools_used=used,
                                       answer_found=draft["answer_found"]),
                }
            for call in response.tool_calls:
                used.append(call["name"])
                try:
                    output = tools[call["name"]].invoke(call["args"])
                except Exception as exc:
                    output = f"Tool error: {exc}"
                if call["name"] != "search_knowledge_base":
                    outputs.append(output)
                messages.append(ToolMessage(content=output, tool_call_id=call["id"]))
        raise RuntimeError("agent did not submit a reply")
    except Exception as exc:
        log.error("resolution_failed", error=str(exc))
        return {
            "draft": {}, "passages": passages, "tool_outputs": outputs,
            "agent_logs": _log(state, "resolution", error=str(exc)[:200]),
        }


def _is_grounded(question: str, reply: str, passages: list[dict]) -> bool:
    """LLM judge: do these passages really answer the question the reply claims to answer?"""
    check = llm.structured(
        GroundingCheck,
        [
            SystemMessage(content=GROUNDING_SYSTEM),
            HumanMessage(content=(
                f"<customer_message>\n{question[:2000]}\n</customer_message>\n"
                f"<reply>\n{reply}\n</reply>\n"
                f"<passages>\n{_format_passages(passages)}\n</passages>"
            )),
        ],
    )
    return check.passages_answer_question and check.all_claims_supported


def verify(state: SupportState) -> dict:
    """Check citations and numbers in code, then have a second model judge the answer."""
    draft = state.get("draft") or {}
    passages = state.get("passages", [])
    customer_text = [state.get("raw_message", "")] + [
        t["content"] for t in state.get("history", []) if t["role"] == "customer"
    ]
    problems = citations.verify(
        draft.get("reply", ""), draft.get("citations", []), passages,
        customer_text + state.get("tool_outputs", []),
    )
    cited = {c["passage_id"] for c in draft.get("citations", [])}
    supporting = [p for p in passages if p["id"] in cited]
    confidence = max((p.get("relevance") or 0.0 for p in supporting), default=0.0)
    details = {"verified": not problems, "problems": problems}
    grounded = False
    # Only worth a model call if the reply could otherwise be sent automatically.
    if draft.get("answer_found") and not problems:
        try:
            grounded = _is_grounded(state.get("raw_message", ""), draft["reply"], supporting)
            details["grounded"] = grounded
        except Exception as exc:
            log.error("grounding_check_failed", error=str(exc))
            details["error"] = str(exc)[:200]
    return {
        "knowledge_result": {
            "grounded": grounded,
            "answer_found": bool(draft.get("answer_found")),
            "confidence": confidence,
            "citations": draft.get("citations", []),
            "citations_verified": not problems,
            "citation_problems": problems,
            "sources": sorted({p["title"] for p in supporting}),
            "relevant_docs": passages,
        },
        "agent_logs": _log(state, "verification", **details),
    }


def finalize(state: SupportState) -> dict:
    """Decide what happens to the ticket and assemble the reply."""
    action, reasoning, team = policy.decide(state)
    draft = state.get("draft") or {}
    company = get_settings().company_name
    greeting = f"Hi {state.get('customer_name') or 'there'},"

    body = draft.get("reply", "").strip()
    if not body:
        body = (
            f"{greeting}\n\nThank you for contacting {company}. We have received your message "
            "and a member of our team will follow up shortly."
        )
    if action.value == "ask_more_info" and draft.get("missing_information"):
        missing = [m for m in draft["missing_information"] if m.lower() not in body.lower()]
        if missing:
            body += "\n\nTo help further we need:\n" + "\n".join(f"- {m}" for m in missing)
    body += f"\n\nBest regards,\nThe {company} Support Team"

    needs_approval = action.value != "auto_reply"
    status = "escalated" if action.value == "escalate" else (
        "waiting_approval" if needs_approval else "approved"
    )
    flags = (state.get("triage") or {}).get("risk_flags", [])
    return {
        "decision_result": {"action": action.value, "reasoning": reasoning,
                            "assigned_team": team},
        "policy_result": {
            "escalation_required": action.value == "escalate",
            "can_auto_resolve": not needs_approval,
            "constraints": flags,
        },
        "response_result": {
            "subject": f"Your {state.get('category', 'support')} request "
                       f"({state.get('ticket_id', '')})",
            "body": body,
            "channel": state.get("channel", "api"),
            "requires_human_approval": needs_approval,
        },
        "status": status,
        "agent_logs": _log(state, "decision", action=action.value, reasoning=reasoning),
    }
