"""
Approvals API Router
POST /approvals/{ticket_id}/approve  — Approve a draft response
POST /approvals/{ticket_id}/reject   — Reject with notes
GET  /approvals/pending              — List tickets awaiting approval
"""
from __future__ import annotations

import asyncio
from datetime import datetime

import structlog
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from agents.models import ApprovalRequest
from agents.tools.gmail_tool import send_reply as gmail_send
from db.cache import cache_ticket_state, get_ticket_state
from db.database import Ticket, TicketMessage, get_db

log = structlog.get_logger(__name__)
router = APIRouter()

REVIEWABLE = ("waiting_approval", "escalated")


@router.get("/pending")
async def list_pending_approvals(db: AsyncSession = Depends(get_db)):
    """List all tickets awaiting human approval."""
    result = await db.execute(
        select(Ticket)
        .where(Ticket.status.in_(REVIEWABLE))
        .order_by(Ticket.created_at.desc())
    )
    tickets = result.scalars().all()
    return [
        {
            "ticket_id": t.ticket_id,
            "customer_email": t.customer_email,
            "category": t.category,
            "priority": t.priority,
            "draft_response": (t.response_result or {}).get("body", ""),
            "subject": (t.response_result or {}).get("subject", ""),
            "channel": t.channel,
            "decision": (t.decision_result or {}).get("action", ""),
            "reasoning": (t.decision_result or {}).get("reasoning", ""),
            "created_at": t.created_at.isoformat() if t.created_at else None,
        }
        for t in tickets
    ]


@router.post("/{ticket_id}/approve")
async def approve_ticket(
    ticket_id: str,
    payload: ApprovalRequest,
    db: AsyncSession = Depends(get_db),
):
    """Approve a response and send it to the customer."""
    result = await db.execute(select(Ticket).where(Ticket.ticket_id == ticket_id))
    ticket = result.scalar_one_or_none()
    if not ticket:
        raise HTTPException(404, detail="Ticket not found")
    previous_status = ticket.status
    # Claim the ticket in one statement, and commit before sending, so that two
    # approvals arriving together cannot both deliver the reply.
    claimed = await db.execute(
        update(Ticket)
        .where(Ticket.ticket_id == ticket_id, Ticket.status.in_(REVIEWABLE))
        .values(status="approved")
    )
    if claimed.rowcount != 1:
        raise HTTPException(400, detail="Ticket is not awaiting approval, cannot approve")
    await db.commit()

    response_result = ticket.response_result or {}
    final_body = payload.modified_response or response_result.get("body", "")
    subject = response_result.get("subject", f"Re: {ticket.category} support request")
    channel = ticket.channel

    # Send via the source channel. We only claim a reply was *sent* when a real
    # delivery actually happened — otherwise the ticket stays "approved" and
    # `final_sent` reflects the truth for the UI.
    sent = False
    if channel == "gmail":
        try:
            sent = await asyncio.to_thread(
                gmail_send,
                to_email=ticket.customer_email,
                subject=subject,
                body=final_body,
            )
        except Exception:
            # Nothing was delivered: put the ticket back in the queue.
            await db.execute(
                update(Ticket)
                .where(Ticket.ticket_id == ticket_id)
                .values(status=previous_status)
            )
            await db.commit()
            raise
    elif channel == "slack":
        # We don't store the customer's Slack channel/thread for API-ingested
        # tickets, so there is no real delivery target here. Using the email
        # address as a channel name would post to a bogus channel, so instead we
        # mark the reply as undelivered and leave it for the ops UI to send.
        log.warning(
            "slack_reply_not_delivered",
            ticket_id=ticket_id,
            reason="no_customer_slack_channel_available",
        )
    else:
        # API/webhook/website channels: delivery is handled by the caller, so we
        # record the approval without pretending we sent anything.
        log.info(
            "ticket_approved_no_channel_delivery",
            ticket_id=ticket_id,
            channel=channel,
        )

    ticket.human_approved = True
    ticket.approval_notes = payload.notes
    ticket.approved_at = datetime.utcnow()
    ticket.final_sent = sent
    ticket.sent_at = datetime.utcnow() if sent else None
    ticket.status = "sent" if sent else "approved"
    if payload.modified_response:
        ticket.response_result = {**response_result, "body": final_body}
    db.add(TicketMessage(ticket_id=ticket_id, role="agent", content=final_body))

    await db.commit()
    # Preserve the rich cached state (response/decision details) so the UI
    # poll keeps showing them after approval instead of being stripped down.
    cached = await get_ticket_state(ticket_id) or {}
    cached.update(
        {
            "ticket_id": ticket_id,
            "status": ticket.status,
            "human_approved": True,
            "approval_notes": payload.notes,
            "final_sent": sent,
        }
    )
    await cache_ticket_state(ticket_id, cached)

    log.info("ticket_approved", ticket_id=ticket_id, sent=sent, channel=channel)
    return {"ticket_id": ticket_id, "status": ticket.status, "sent": sent}


@router.post("/{ticket_id}/reject")
async def reject_ticket(
    ticket_id: str,
    payload: ApprovalRequest,
    db: AsyncSession = Depends(get_db),
):
    """Reject a response draft — ticket goes back to waiting_approval with notes."""
    result = await db.execute(select(Ticket).where(Ticket.ticket_id == ticket_id))
    ticket = result.scalar_one_or_none()
    if not ticket:
        raise HTTPException(404, detail="Ticket not found")

    # One statement, so a reply that is being sent cannot also be marked rejected.
    rejected = await db.execute(
        update(Ticket)
        .where(Ticket.ticket_id == ticket_id, Ticket.status.in_(REVIEWABLE))
        .values(human_approved=False, approval_notes=payload.notes)
    )
    if rejected.rowcount != 1:
        raise HTTPException(400, detail="Ticket is not awaiting approval, cannot reject")

    await db.commit()
    cached = await get_ticket_state(ticket_id) or {}
    cached.update(
        {
            "ticket_id": ticket_id,
            "status": ticket.status,
            "human_approved": False,
            "approval_notes": payload.notes,
        }
    )
    await cache_ticket_state(ticket_id, cached)

    log.info("ticket_rejected", ticket_id=ticket_id, notes=payload.notes)
    return {"ticket_id": ticket_id, "status": ticket.status, "notes": payload.notes}
