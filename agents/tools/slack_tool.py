"""
Slack Integration Tool
- Post support replies to Slack channels
- Send escalation notifications with rich formatting
- Post approval request notifications
"""
from __future__ import annotations

from typing import Optional

import structlog

from config.settings import get_settings

log = structlog.get_logger(__name__)


def _get_client():
    from slack_sdk import WebClient
    settings = get_settings()
    if not settings.slack_bot_token:
        raise RuntimeError("Slack not configured. Set SLACK_BOT_TOKEN.")
    return WebClient(token=settings.slack_bot_token)


def send_reply(
    channel: str,
    message: str,
    thread_ts: Optional[str] = None,
) -> bool:
    """Post a support reply to a Slack channel."""
    try:
        client = _get_client()
        kwargs = {"channel": channel, "text": message}
        if thread_ts:
            kwargs["thread_ts"] = thread_ts
        client.chat_postMessage(**kwargs)
        log.info("slack_reply_sent", channel=channel)
        return True
    except Exception as exc:
        log.error("slack_send_failed", error=str(exc), channel=channel)
        return False


def send_escalation_alert(
    ticket_id: str,
    customer_email: str,
    category: str,
    priority: str,
    reason: str,
    assigned_team: str,
    draft_response: str,
) -> bool:
    """Send a rich escalation notification to the support escalation channel."""
    settings = get_settings()
    channel = settings.human_approval_slack_channel

    priority_emoji = {
        "critical": "🚨",
        "high": "🔴",
        "medium": "🟡",
        "low": "🟢",
    }.get(priority.lower(), "⚪")

    blocks = [
        {
            "type": "header",
            "text": {
                "type": "plain_text",
                "text": f"{priority_emoji} Ticket Escalation — {ticket_id}",
            },
        },
        {
            "type": "section",
            "fields": [
                {"type": "mrkdwn", "text": f"*Customer:*\n{customer_email}"},
                {"type": "mrkdwn", "text": f"*Category:*\n{category}"},
                {"type": "mrkdwn", "text": f"*Priority:*\n{priority.upper()}"},
                {"type": "mrkdwn", "text": f"*Assigned to:*\n{assigned_team}"},
            ],
        },
        {
            "type": "section",
            "text": {"type": "mrkdwn", "text": f"*Escalation reason:*\n{reason}"},
        },
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": f"*Draft response preview:*\n```{draft_response[:300]}...```",
            },
        },
        {
            "type": "actions",
            "elements": [
                {
                    "type": "button",
                    "text": {"type": "plain_text", "text": "✅ Approve"},
                    "style": "primary",
                    "value": f"approve:{ticket_id}",
                    "action_id": "approve_ticket",
                },
                {
                    "type": "button",
                    "text": {"type": "plain_text", "text": "✏️ Review & Edit"},
                    "value": f"edit:{ticket_id}",
                    "action_id": "edit_ticket",
                },
                {
                    "type": "button",
                    "text": {"type": "plain_text", "text": "❌ Reject"},
                    "style": "danger",
                    "value": f"reject:{ticket_id}",
                    "action_id": "reject_ticket",
                },
            ],
        },
    ]

    try:
        client = _get_client()
        client.chat_postMessage(channel=channel, blocks=blocks, text=f"Escalation: {ticket_id}")
        log.info("escalation_alert_sent", ticket_id=ticket_id, channel=channel)
        return True
    except Exception as exc:
        log.error("slack_escalation_failed", error=str(exc), ticket_id=ticket_id)
        return False


def send_approval_request(
    ticket_id: str,
    customer_email: str,
    priority: str,
    draft_response: str,
    approval_url: str,
) -> bool:
    """Send a human approval request for a drafted response."""
    settings = get_settings()
    channel = settings.human_approval_slack_channel

    blocks = [
        {
            "type": "header",
            "text": {
                "type": "plain_text",
                "text": f"📋 Approval Required — {ticket_id}",
            },
        },
        {
            "type": "section",
            "fields": [
                {"type": "mrkdwn", "text": f"*Customer:*\n{customer_email}"},
                {"type": "mrkdwn", "text": f"*Priority:*\n{priority.upper()}"},
            ],
        },
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": f"*Draft response:*\n```{draft_response[:400]}```",
            },
        },
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": f"<{approval_url}|🔗 Review in Operations Center>",
            },
        },
    ]

    try:
        client = _get_client()
        client.chat_postMessage(channel=channel, blocks=blocks, text=f"Approval needed: {ticket_id}")
        return True
    except Exception as exc:
        log.error("slack_approval_failed", error=str(exc))
        return False
