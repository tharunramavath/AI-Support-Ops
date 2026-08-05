"""
Gmail Integration Tool
- OAuth2 authentication
- Read unread support emails from inbox
- Send reply emails after human approval
"""
from __future__ import annotations

import base64
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path
from typing import Optional

import structlog

from config.settings import get_settings

log = structlog.get_logger(__name__)

SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.send",
    "https://www.googleapis.com/auth/gmail.modify",
]


def _get_credentials():
    """Load or refresh OAuth2 credentials."""
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow

    settings = get_settings()
    token_path = Path(settings.gmail_token_file)

    creds = None
    if token_path.exists():
        creds = Credentials.from_authorized_user_file(str(token_path), SCOPES)

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            if not settings.gmail_client_id:
                raise RuntimeError(
                    "Gmail not configured. Set GMAIL_CLIENT_ID and GMAIL_CLIENT_SECRET."
                )
            client_config = {
                "installed": {
                    "client_id": settings.gmail_client_id,
                    "client_secret": settings.gmail_client_secret,
                    "redirect_uris": [settings.gmail_redirect_uri],
                    "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                    "token_uri": "https://oauth2.googleapis.com/token",
                }
            }
            flow = InstalledAppFlow.from_client_config(client_config, SCOPES)
            creds = flow.run_local_server(port=0)

        token_path.parent.mkdir(parents=True, exist_ok=True)
        with open(token_path, "w") as f:
            f.write(creds.to_json())

    return creds


def _build_service():
    from googleapiclient.discovery import build
    return build("gmail", "v1", credentials=_get_credentials())


def fetch_unread_support_emails(max_results: int = 10) -> list[dict]:
    """
    Fetch unread emails from the support inbox.
    Returns a list of dicts with: id, from, subject, body, received_at
    """
    try:
        service = _build_service()
        result = service.users().messages().list(
            userId="me",
            q="is:unread label:INBOX",
            maxResults=max_results,
        ).execute()

        messages = result.get("messages", [])
        emails = []

        for msg in messages:
            full = service.users().messages().get(
                userId="me", id=msg["id"], format="full"
            ).execute()

            headers = {
                h["name"].lower(): h["value"]
                for h in full["payload"].get("headers", [])
            }

            body = _extract_body(full["payload"])
            emails.append(
                {
                    "gmail_id": msg["id"],
                    "from": headers.get("from", ""),
                    "subject": headers.get("subject", ""),
                    "body": body,
                    "received_at": headers.get("date", ""),
                }
            )

        return emails

    except Exception as exc:
        log.error("gmail_fetch_failed", error=str(exc))
        return []


def send_reply(
    to_email: str,
    subject: str,
    body: str,
    in_reply_to_id: Optional[str] = None,
) -> bool:
    """Send a reply email. Returns True on success."""
    try:
        service = _build_service()

        message = MIMEMultipart("alternative")
        message["To"] = to_email
        message["Subject"] = subject if subject.startswith("Re:") else f"Re: {subject}"

        if in_reply_to_id:
            message["In-Reply-To"] = in_reply_to_id
            message["References"] = in_reply_to_id

        message.attach(MIMEText(body, "plain"))

        encoded = base64.urlsafe_b64encode(message.as_bytes()).decode()
        service.users().messages().send(
            userId="me",
            body={"raw": encoded},
        ).execute()

        log.info("gmail_reply_sent", to=to_email, subject=subject)
        return True

    except Exception as exc:
        log.error("gmail_send_failed", error=str(exc), to=to_email)
        return False


def mark_as_read(gmail_id: str) -> None:
    """Mark an email as read after processing."""
    try:
        service = _build_service()
        service.users().messages().modify(
            userId="me",
            id=gmail_id,
            body={"removeLabelIds": ["UNREAD"]},
        ).execute()
    except Exception as exc:
        log.warning("gmail_mark_read_failed", id=gmail_id, error=str(exc))


def _extract_body(payload: dict) -> str:
    """Recursively extract plain text body from Gmail payload."""
    if payload.get("mimeType") == "text/plain":
        data = payload.get("body", {}).get("data", "")
        if data:
            return base64.urlsafe_b64decode(data + "==").decode("utf-8", errors="replace")

    for part in payload.get("parts", []):
        text = _extract_body(part)
        if text:
            return text

    return ""
