"""
Gmail Poller — runs as a background service.
Polls Gmail every N seconds for unread support emails,
submits them as tickets via the API, and marks them as read.
"""
from __future__ import annotations

import os
import sys
import time

import requests
import structlog

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from agents.tools.gmail_tool import fetch_unread_support_emails, mark_as_read

log = structlog.get_logger(__name__)

API_BASE = os.getenv("INTERNAL_API_BASE", "http://localhost:8080/api/v1")
POLL_INTERVAL = int(os.getenv("GMAIL_POLL_INTERVAL_SECONDS", "60"))


def extract_email_address(from_header: str) -> str:
    """Extract clean email address from 'Name <email@domain.com>' format."""
    if "<" in from_header and ">" in from_header:
        return from_header.split("<")[1].rstrip(">").strip()
    return from_header.strip()


def extract_name(from_header: str) -> str:
    """Extract display name from email header."""
    if "<" in from_header:
        return from_header.split("<")[0].strip().strip('"')
    return ""


def process_email(email: dict) -> bool:
    """Submit an email as a support ticket. Returns True on success."""
    customer_email = extract_email_address(email.get("from", ""))
    customer_name = extract_name(email.get("from", ""))
    subject = email.get("subject", "")
    body = email.get("body", "")

    if not customer_email or not body.strip():
        log.warning("skipping_empty_email", gmail_id=email.get("gmail_id"))
        return False

    # Combine subject + body for context
    full_message = f"Subject: {subject}\n\n{body}" if subject else body

    payload = {
        "raw_message": full_message[:10000],  # Truncate very long emails
        "customer_email": customer_email,
        "customer_name": customer_name,
        "channel": "gmail",
        "attachments": [],
    }

    try:
        r = requests.post(f"{API_BASE}/tickets", json=payload, timeout=15)
        if r.ok:
            ticket_id = r.json().get("ticket_id")
            log.info(
                "email_submitted",
                gmail_id=email["gmail_id"],
                ticket_id=ticket_id,
                from_email=customer_email,
            )
            return True
        else:
            log.error("ticket_submit_failed", status=r.status_code, body=r.text[:200])
            return False
    except Exception as exc:
        log.error("ticket_submit_error", error=str(exc))
        return False


def main():
    log.info(
        "gmail_poller_started",
        poll_interval=POLL_INTERVAL,
        api=API_BASE,
    )

    while True:
        try:
            emails = fetch_unread_support_emails(max_results=20)
            if emails:
                log.info("emails_found", count=len(emails))
                for email in emails:
                    success = process_email(email)
                    if success:
                        mark_as_read(email["gmail_id"])
                    time.sleep(1)  # Rate limit API calls
            else:
                log.debug("no_new_emails")

        except KeyboardInterrupt:
            log.info("gmail_poller_stopped")
            break
        except Exception as exc:
            log.error("poller_error", error=str(exc))

        time.sleep(POLL_INTERVAL)


if __name__ == "__main__":
    main()
