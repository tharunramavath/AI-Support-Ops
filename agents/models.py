"""
Shared Pydantic models and TypedDicts for the LangGraph agent state.
Every agent reads from and writes to SupportState.
"""
from __future__ import annotations

import uuid
from datetime import datetime
from enum import Enum
from typing import Any, Optional

from pydantic import BaseModel, Field, field_validator
from typing_extensions import TypedDict


# ─────────────────────────────────────────────
# Enumerations
# ─────────────────────────────────────────────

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


class Sentiment(str, Enum):
    POSITIVE = "positive"
    NEUTRAL = "neutral"
    NEGATIVE = "negative"
    ANGRY = "angry"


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


# ─────────────────────────────────────────────
# Sub-models (agent outputs)
# ─────────────────────────────────────────────

class IntentResult(BaseModel):
    intent: str
    sentiment: Sentiment
    required_action: str
    confidence: float = Field(ge=0.0, le=1.0)
    key_entities: list[str] = Field(default_factory=list)
    is_urgent_language: bool = False


class KnowledgeResult(BaseModel):
    relevant_docs: list[dict[str, Any]] = Field(default_factory=list)
    answer_found: bool = False
    answer_summary: str = ""
    sources: list[str] = Field(default_factory=list)
    confidence: float = Field(ge=0.0, le=1.0, default=0.0)


class PriorityResult(BaseModel):
    priority: TicketPriority
    score: int = Field(ge=0, le=100)
    reasons: list[str] = Field(default_factory=list)
    sla_hours: int


class PolicyResult(BaseModel):
    applicable_policies: list[str] = Field(default_factory=list)
    policy_summary: str = ""
    constraints: list[str] = Field(default_factory=list)
    can_auto_resolve: bool = False
    escalation_required: bool = False


class CustomerHistoryResult(BaseModel):
    customer_id: Optional[str] = None
    is_vip: bool = False
    total_tickets: int = 0
    open_tickets: int = 0
    previous_issues: list[str] = Field(default_factory=list)
    subscription_tier: Optional[str] = None
    account_health: str = "unknown"
    lifetime_value: Optional[float] = None


class DecisionResult(BaseModel):
    action: DecisionAction
    reasoning: str
    confidence: float = Field(ge=0.0, le=1.0)
    assigned_team: Optional[str] = None
    follow_up_questions: list[str] = Field(default_factory=list)


class ResponseResult(BaseModel):
    subject: str = ""
    body: str
    channel: ChannelSource
    tone: str = "professional"
    requires_human_approval: bool = True
    draft_version: int = 1


# ─────────────────────────────────────────────
# Main LangGraph State
# ─────────────────────────────────────────────

class SupportState(TypedDict, total=False):
    # Input
    ticket_id: str
    raw_message: str
    customer_email: str
    customer_name: str
    channel: str
    received_at: str
    attachments: list[str]

    # Dispatcher output
    category: str

    # Agent outputs
    intent_result: dict
    knowledge_result: dict
    priority_result: dict
    policy_result: dict
    customer_history_result: dict
    decision_result: dict
    response_result: dict

    # Workflow control
    status: str
    error: Optional[str]
    agent_logs: list[dict]
    human_approved: Optional[bool]
    approval_notes: str
    final_sent: bool
    processing_time_ms: int
    langfuse_trace_id: Optional[str]

    # Internal: the Langfuse trace client threaded through the graph so every
    # node (including ThreadPoolExecutor workers) attaches spans to the right
    # trace. Declared in the schema so LangGraph doesn't strip it; realistic
    # JSON serialisation of states strips it before storage (see graph.py).
    langfuse_trace_client: Optional[Any]


# ─────────────────────────────────────────────
# API-level schemas
# ─────────────────────────────────────────────

class InboundTicket(BaseModel):
    raw_message: str = Field(..., min_length=1, max_length=50_000)
    customer_email: str
    customer_name: str = ""
    channel: ChannelSource = ChannelSource.API
    attachments: list[str] = Field(default_factory=list)

    @field_validator("customer_email")
    @classmethod
    def _validate_email(cls, v: str) -> str:
        """Basic sanity check on the customer email address."""
        v = v.strip().lower()
        if "@" not in v or "." not in v.split("@")[-1] or len(v) < 6:
            raise ValueError(f"Invalid email address: {v!r}")
        return v


class TicketResponse(BaseModel):
    ticket_id: str
    status: TicketStatus
    category: Optional[TicketCategory] = None
    priority: Optional[TicketPriority] = None
    action: Optional[DecisionAction] = None
    draft_response: Optional[str] = None
    requires_approval: bool = True
    created_at: datetime = Field(default_factory=datetime.utcnow)


class ApprovalRequest(BaseModel):
    ticket_id: str
    approved: bool
    notes: str = ""
    modified_response: Optional[str] = None


class KnowledgeDocumentIn(BaseModel):
    title: str
    content: str
    source: str = "manual"
    tags: list[str] = Field(default_factory=list)


def new_ticket_id() -> str:
    return f"TKT-{uuid.uuid4().hex[:8].upper()}"
