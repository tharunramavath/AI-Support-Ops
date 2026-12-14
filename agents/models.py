"""Enums, the shared LangGraph state and API schemas."""
from __future__ import annotations

import uuid
from datetime import datetime
from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field, field_validator
from typing_extensions import TypedDict


class TicketCategory(str, Enum):
    BILLING = "billing"
    TECHNICAL = "technical"
    REFUND = "refund"
    SALES = "sales"
    COMPLAINT = "complaint"
    GENERAL = "general"
    UNKNOWN = "unknown"


class TicketPriority(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class DecisionAction(str, Enum):
    AUTO_REPLY = "auto_reply"
    ESCALATE = "escalate"
    ASSIGN_ENGINEER = "assign_engineer"
    ASK_MORE_INFO = "ask_more_info"
    HUMAN_REVIEW = "human_review"


class TicketStatus(str, Enum):
    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    WAITING_APPROVAL = "waiting_approval"
    APPROVED = "approved"
    SENT = "sent"
    ESCALATED = "escalated"
    ERROR = "error"
    CLOSED = "closed"


class ChannelSource(str, Enum):
    GMAIL = "gmail"
    SLACK = "slack"
    WHATSAPP = "whatsapp"
    WEBSITE = "website"
    FORM = "form"
    API = "api"


# ─── LLM tool schemas ────────────────────────────────────────────────────────

RiskFlag = Literal[
    "security_incident", "data_breach", "payment_fraud", "legal_threat",
    "media_inquiry", "api_outage", "data_corruption", "confirmed_bug",
]
RequestedAction = Literal["account_deletion", "security_reset", "refund"]


class Triage(BaseModel):
    """Record the classification of a support message."""

    category: Literal["billing", "technical", "refund", "sales", "complaint", "general"]
    priority: Literal["low", "medium", "high", "critical"]
    sentiment: Literal["positive", "neutral", "negative", "angry"]
    intent: str = Field(description="What the customer wants, in one sentence")
    risk_flags: list[RiskFlag] = Field(default_factory=list)
    requested_actions: list[RequestedAction] = Field(default_factory=list)
    search_query: str = Field(description="Standalone documentation search query")


class Citation(BaseModel):
    passage_id: str
    quote: str = Field(description="Text copied exactly from that passage")


class submit_reply(BaseModel):
    """Submit the final reply to the customer."""

    reply: str
    answer_found: bool = Field(description="The documentation answered the question")
    citations: list[Citation] = Field(default_factory=list)
    missing_information: list[str] = Field(default_factory=list)


class GroundingCheck(BaseModel):
    """Judge whether a drafted reply is safe to send without a person reading it."""

    passages_answer_question: bool = Field(
        description="The passages contain the specific thing the customer asked for"
    )
    all_claims_supported: bool = Field(
        description="Every statement about the product or policy is stated in the passages"
    )


# ─── Graph state ─────────────────────────────────────────────────────────────

class SupportState(TypedDict, total=False):
    ticket_id: str
    raw_message: str  # the latest customer message
    history: list[dict]  # earlier turns: {"role": "customer"|"agent", "content": str}
    customer_email: str
    customer_name: str
    channel: str

    category: str
    triage: dict
    customer_history_result: dict
    intent_result: dict
    priority_result: dict
    knowledge_result: dict
    policy_result: dict
    decision_result: dict
    response_result: dict

    passages: list[dict]
    tool_outputs: list[str]
    draft: dict

    status: str
    error: str | None
    agent_logs: list[dict]
    processing_time_ms: int
    langfuse_trace_client: object | None


# ─── API schemas ─────────────────────────────────────────────────────────────

class InboundTicket(BaseModel):
    raw_message: str = Field(..., min_length=1, max_length=50_000)
    customer_email: str
    customer_name: str = ""
    channel: ChannelSource = ChannelSource.API

    @field_validator("customer_email")
    @classmethod
    def _validate_email(cls, v: str) -> str:
        v = v.strip().lower()
        if "@" not in v or "." not in v.split("@")[-1] or len(v) < 6:
            raise ValueError(f"Invalid email address: {v!r}")
        return v


class FollowUpMessage(BaseModel):
    message: str = Field(..., min_length=1, max_length=50_000)


class TicketResponse(BaseModel):
    ticket_id: str
    status: TicketStatus
    category: TicketCategory | None = None
    priority: TicketPriority | None = None
    action: DecisionAction | None = None
    draft_response: str | None = None
    requires_approval: bool = True
    created_at: datetime = Field(default_factory=datetime.utcnow)


class ApprovalRequest(BaseModel):
    ticket_id: str
    approved: bool
    notes: str = ""
    modified_response: str | None = None


class KnowledgeDocumentIn(BaseModel):
    title: str
    content: str
    source: str = "manual"
    tags: list[str] = Field(default_factory=list)


def new_ticket_id() -> str:
    return f"TKT-{uuid.uuid4().hex[:8].upper()}"
