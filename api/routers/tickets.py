"""
Tickets API Router
POST /tickets           — Submit a new support ticket
POST /tickets/{id}/messages — Customer follow-up on a ticket
GET  /tickets           — List tickets (with filters)
GET  /tickets/{id}      — Get ticket details
GET  /tickets/{id}/status — Poll status (UI uses this)
"""
from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from typing import Optional

import structlog
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from agents.graph import run_support_workflow
from agents.models import (
    FollowUpMessage,
    InboundTicket,
    TicketResponse,
    TicketStatus,
    new_ticket_id,
)
from db.cache import (
    cache_ticket_state,
    check_rate_limit,
    get_ticket_state,
    is_duplicate_ticket,
    register_ticket_hash,
)
from db.database import Customer, Ticket, TicketMessage, get_db
from monitoring.tracer import record_decision_score, start_trace

log = structlog.get_logger(__name__)
router = APIRouter()
_executor = ThreadPoolExecutor(max_workers=10)


async def _run_workflow_background(
    ticket_id: str, state_dict: dict, trace=None
) -> None:
    """
    Run the agent workflow and persist results.

    Executes in a thread-pool executor because the LangGraph workflow performs
    blocking I/O (LLM calls, ChromaDB) and must not stall the event loop.
    """
    from db.database import get_session_factory

    loop = asyncio.get_event_loop()
    try:
        # Run CPU/IO-bound workflow in thread pool
        final_state = await loop.run_in_executor(
            _executor,
            lambda: run_support_workflow(
                raw_message=state_dict["raw_message"],
                customer_email=state_dict["customer_email"],
                customer_name=state_dict.get("customer_name", ""),
                channel=state_dict.get("channel", "api"),
                history=state_dict.get("history", []),
                ticket_id=ticket_id,
                trace=trace,
            ),
        )

        # Record outcome metrics for the ticket trace. Agent spans are
        # recorded inside the workflow itself (nested under the trace).
        if trace is not None:
            decision_r = final_state.get("decision_result") or {}
            priority_r = final_state.get("priority_result") or {}
            record_decision_score(
                trace,
                decision=decision_r.get("action", ""),
                priority=priority_r.get("priority", ""),
                processing_time_ms=final_state.get("processing_time_ms", 0),
                human_approved=final_state.get("human_approved"),
            )

        # Persist to DB
        factory = get_session_factory()
        async with factory() as session:
            result = await session.execute(
                select(Ticket).where(Ticket.ticket_id == ticket_id)
            )
            ticket_row = result.scalar_one_or_none()
            if ticket_row:
                ticket_row.category = final_state.get("category")
                priority_r = final_state.get("priority_result") or {}
                ticket_row.priority = priority_r.get("priority")
                ticket_row.status = final_state.get("status", "in_progress")
                ticket_row.intent_result = final_state.get("intent_result")
                ticket_row.knowledge_result = final_state.get("knowledge_result")
                ticket_row.priority_result = final_state.get("priority_result")
                ticket_row.policy_result = final_state.get("policy_result")
                ticket_row.customer_history_result = final_state.get("customer_history_result")
                ticket_row.decision_result = final_state.get("decision_result")
                ticket_row.response_result = final_state.get("response_result")
                ticket_row.processing_time_ms = final_state.get("processing_time_ms")
                ticket_row.agent_logs = final_state.get("agent_logs")
                ticket_row.error = final_state.get("error")
                await session.commit()

        # Internal working data is not part of the public ticket state.
        for key in ("passages", "tool_outputs", "draft"):
            final_state.pop(key, None)
        await cache_ticket_state(ticket_id, final_state)

        # Trigger Slack approval notification if configured
        try:
            response_r = final_state.get("response_result") or {}
            priority_r = final_state.get("priority_result") or {}
            decision_r = final_state.get("decision_result") or {}
            action = decision_r.get("action", "")

            if action == "escalate":
                # Escalation has a dedicated Slack alert; no delivery to customer.
                from agents.tools.slack_tool import send_escalation_alert
                await asyncio.to_thread(
                    send_escalation_alert,
                    ticket_id=ticket_id,
                    customer_email=state_dict["customer_email"],
                    category=final_state.get("category", "unknown"),
                    priority=priority_r.get("priority", "medium"),
                    reason=decision_r.get("reasoning", ""),
                    assigned_team=decision_r.get("assigned_team", "support"),
                    draft_response=response_r.get("body", ""),
                    approval_url=f"http://localhost:8501/?ticket={ticket_id}",
                )
            elif action == "auto_reply" and not response_r.get(
                "requires_human_approval", True
            ):
                # Auto-reply needs no human approval — deliver it immediately and
                # record the outcome so final_sent/status reflect reality.
                await _deliver_auto_reply(
                    ticket_id=ticket_id,
                    state_dict=state_dict,
                    response_r=response_r,
                    final_state=final_state,
                )
            elif response_r.get("requires_human_approval"):
                from agents.tools.slack_tool import send_approval_request
                await asyncio.to_thread(
                    send_approval_request,
                    ticket_id=ticket_id,
                    customer_email=state_dict["customer_email"],
                    priority=priority_r.get("priority", "medium"),
                    draft_response=response_r.get("body", ""),
                    approval_url=f"http://localhost:8501/?ticket={ticket_id}",
                )
        except Exception as exc:
            log.warning("slack_notification_failed", error=str(exc))

    except Exception as exc:
        log.error("background_workflow_failed", ticket_id=ticket_id, error=str(exc))
        await cache_ticket_state(
            ticket_id,
            {"ticket_id": ticket_id, "status": "error", "error": str(exc)},
        )
        # Keep the DB record consistent with the cache: mark it errored too.
        try:
            factory = get_session_factory()
            async with factory() as session:
                result = await session.execute(
                    select(Ticket).where(Ticket.ticket_id == ticket_id)
                )
                ticket_row = result.scalar_one_or_none()
                if ticket_row:
                    ticket_row.status = "error"
                    ticket_row.error = str(exc)
                    await session.commit()
        except Exception as db_exc:
            log.error(
                "db_error_marking_failed",
                ticket_id=ticket_id,
                error=str(db_exc),
            )


async def _deliver_auto_reply(
    ticket_id: str,
    state_dict: dict,
    response_r: dict,
    final_state: dict,
) -> None:
    """
    Deliver an auto-reply (no human approval needed) and persist the outcome.
    Only Gmail has a real sender; other channels record delivery intent in
    the logs/cache so the status reflects what actually happened.
    """
    from db.cache import cache_ticket_state
    from db.database import get_session_factory
    from agents.tools.gmail_tool import send_reply as gmail_send

    channel = state_dict.get("channel", "api")
    subject = response_r.get("subject", "")
    body = response_r.get("body", "")
    sent = False

    if channel == "gmail":
        sent = await asyncio.to_thread(
            gmail_send,
            to_email=state_dict["customer_email"],
            subject=subject,
            body=body,
        )
    else:
        log.info(
            "auto_reply_no_channel_delivery",
            ticket_id=ticket_id,
            channel=channel,
        )

    final_state["final_sent"] = sent
    final_state["status"] = "sent" if sent else "approved"
    if not sent:
        final_state.setdefault("agent_logs", []).append(
            {
                "agent": "delivery",
                "channel": channel,
                "error": "auto_reply could not be delivered (no sender for channel)",
            }
        )

    await cache_ticket_state(ticket_id, final_state)

    try:
        factory = get_session_factory()
        async with factory() as session:
            result = await session.execute(
                select(Ticket).where(Ticket.ticket_id == ticket_id)
            )
            ticket_row = result.scalar_one_or_none()
            if ticket_row:
                ticket_row.final_sent = sent
                ticket_row.status = final_state["status"]
                session.add(TicketMessage(ticket_id=ticket_id, role="agent", content=body))
                ticket_row.agent_logs = final_state.get("agent_logs")
                await session.commit()
    except Exception as exc:
        log.error("db_error_auto_reply", ticket_id=ticket_id, error=str(exc))

    log.info(
        "auto_reply_delivered",
        ticket_id=ticket_id,
        channel=channel,
        sent=sent,
    )


@router.post("", response_model=TicketResponse, status_code=202)
async def submit_ticket(
    payload: InboundTicket,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
):
    """
    Submit a support ticket. Processing happens asynchronously.
    Poll GET /tickets/{id}/status for updates.
    """
    # Rate limit check
    allowed, count = await check_rate_limit(payload.customer_email)
    if not allowed:
        raise HTTPException(429, detail=f"Rate limit exceeded ({count} tickets/hour)")

    # Deduplication
    dup_id = await is_duplicate_ticket(payload.customer_email, payload.raw_message)
    if dup_id:
        log.info("duplicate_ticket_detected", existing_id=dup_id)
        cached = await get_ticket_state(dup_id)
        if cached:
            return TicketResponse(
                ticket_id=dup_id,
                status=TicketStatus(cached.get("status", "in_progress")),
            )

    ticket_id = new_ticket_id()

    # Ensure customer record exists
    result = await db.execute(
        select(Customer).where(Customer.email == payload.customer_email)
    )
    customer = result.scalar_one_or_none()
    if not customer:
        customer = Customer(
            email=payload.customer_email,
            name=payload.customer_name,
        )
        db.add(customer)
        await db.flush()

    # Create ticket DB record
    ticket_row = Ticket(
        ticket_id=ticket_id,
        customer_email=payload.customer_email,
        customer_name=payload.customer_name,
        channel=payload.channel.value,
        raw_message=payload.raw_message,
        status="pending",
    )
    db.add(ticket_row)
    await db.commit()

    # Register for dedup
    await register_ticket_hash(payload.customer_email, payload.raw_message, ticket_id)

    # Start Langfuse trace
    trace = start_trace(ticket_id, payload.customer_email, payload.channel.value)

    # Queue background processing
    state_dict = {
        "raw_message": payload.raw_message,
        "customer_email": payload.customer_email,
        "customer_name": payload.customer_name,
        "channel": payload.channel.value,
    }
    background_tasks.add_task(
        _run_workflow_background, ticket_id, state_dict, trace
    )

    log.info("ticket_submitted", ticket_id=ticket_id, email=payload.customer_email)
    return TicketResponse(ticket_id=ticket_id, status=TicketStatus.PENDING)


@router.post("/{ticket_id}/messages", response_model=TicketResponse, status_code=202)
async def add_message(
    ticket_id: str,
    payload: FollowUpMessage,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
):
    """A customer follow-up. The agents see the conversation so far."""
    result = await db.execute(select(Ticket).where(Ticket.ticket_id == ticket_id))
    ticket = result.scalar_one_or_none()
    if not ticket:
        raise HTTPException(404, detail=f"Ticket {ticket_id} not found")
    allowed, count = await check_rate_limit(ticket.customer_email)
    if not allowed:
        raise HTTPException(429, detail=f"Rate limit exceeded ({count} tickets/hour)")

    # Claim the ticket in one statement so two follow-ups cannot run at once.
    claimed = await db.execute(
        update(Ticket)
        .where(Ticket.ticket_id == ticket_id, Ticket.status.not_in(["pending", "in_progress"]))
        .values(status="pending", human_approved=None, final_sent=False, sent_at=None)
    )
    if claimed.rowcount != 1:
        raise HTTPException(409, detail="The previous message is still being processed")

    rows = await db.execute(
        select(TicketMessage)
        .where(TicketMessage.ticket_id == ticket_id)
        .order_by(TicketMessage.id)
    )
    history = [{"role": "customer", "content": ticket.raw_message}] + [
        {"role": m.role, "content": m.content} for m in rows.scalars()
    ]
    db.add(TicketMessage(ticket_id=ticket_id, role="customer", content=payload.message))
    await db.commit()
    await cache_ticket_state(ticket_id, {"ticket_id": ticket_id, "status": "pending"})

    state_dict = {
        "raw_message": payload.message,
        "history": history,
        "customer_email": ticket.customer_email,
        "customer_name": ticket.customer_name,
        "channel": ticket.channel,
    }
    trace = start_trace(ticket_id, ticket.customer_email, ticket.channel)
    background_tasks.add_task(_run_workflow_background, ticket_id, state_dict, trace)
    return TicketResponse(ticket_id=ticket_id, status=TicketStatus.PENDING)


@router.get("/{ticket_id}/messages")
async def list_messages(ticket_id: str, db: AsyncSession = Depends(get_db)):
    """The conversation on a ticket, oldest first."""
    result = await db.execute(select(Ticket).where(Ticket.ticket_id == ticket_id))
    ticket = result.scalar_one_or_none()
    if not ticket:
        raise HTTPException(404, detail=f"Ticket {ticket_id} not found")
    rows = await db.execute(
        select(TicketMessage)
        .where(TicketMessage.ticket_id == ticket_id)
        .order_by(TicketMessage.id)
    )
    return [{"role": "customer", "content": ticket.raw_message}] + [
        {"role": m.role, "content": m.content} for m in rows.scalars()
    ]


@router.get("/{ticket_id}/status")
async def get_ticket_status(ticket_id: str):
    """Poll for ticket processing status. Checks cache first, then DB."""
    cached = await get_ticket_state(ticket_id)
    if cached:
        return cached

    # Fall back to DB
    from db.database import get_session_factory
    factory = get_session_factory()
    async with factory() as session:
        result = await session.execute(
            select(Ticket).where(Ticket.ticket_id == ticket_id)
        )
        ticket = result.scalar_one_or_none()
        if not ticket:
            raise HTTPException(404, detail=f"Ticket {ticket_id} not found")
        return _ticket_to_dict(ticket)


@router.get("")
async def list_tickets(
    status: Optional[str] = Query(None),
    priority: Optional[str] = Query(None),
    category: Optional[str] = Query(None),
    limit: int = Query(50, le=200),
    offset: int = Query(0),
    db: AsyncSession = Depends(get_db),
):
    """List tickets with optional filters."""
    q = select(Ticket).order_by(Ticket.created_at.desc())
    if status:
        q = q.where(Ticket.status == status)
    if priority:
        q = q.where(Ticket.priority == priority)
    if category:
        q = q.where(Ticket.category == category)
    q = q.limit(limit).offset(offset)

    result = await db.execute(q)
    tickets = result.scalars().all()
    return [_ticket_to_dict(t) for t in tickets]


@router.get("/{ticket_id}")
async def get_ticket(ticket_id: str, db: AsyncSession = Depends(get_db)):
    """Get full ticket details."""
    result = await db.execute(select(Ticket).where(Ticket.ticket_id == ticket_id))
    ticket = result.scalar_one_or_none()
    if not ticket:
        raise HTTPException(404, detail=f"Ticket {ticket_id} not found")
    return _ticket_to_dict(ticket)


def _ticket_to_dict(t: Ticket) -> dict:
    return {
        "ticket_id": t.ticket_id,
        "customer_email": t.customer_email,
        "customer_name": t.customer_name,
        "channel": t.channel,
        "category": t.category,
        "priority": t.priority,
        "status": t.status,
        "intent_result": t.intent_result,
        "knowledge_result": t.knowledge_result,
        "priority_result": t.priority_result,
        "policy_result": t.policy_result,
        "customer_history_result": t.customer_history_result,
        "decision_result": t.decision_result,
        "response_result": t.response_result,
        "human_approved": t.human_approved,
        "approval_notes": t.approval_notes,
        "final_sent": t.final_sent,
        "processing_time_ms": t.processing_time_ms,
        "agent_logs": t.agent_logs,
        "error": t.error,
        "created_at": t.created_at.isoformat() if t.created_at else None,
    }
