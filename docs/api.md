# API Reference

Base URL: `http://localhost:8080` (configurable via `API_BASE` in the UI).
Interactive docs (Swagger): `http://localhost:8080/docs`

All endpoints under `/api/v1/*` return JSON. The API is **eventual-consistency**
oriented: ticket submission returns immediately with a `202`, and the workflow runs
asynchronously in the background.

---

## Health

### `GET /health` — Liveness

```json
{ "status": "ok" }
```

### `GET /health/ready` — Readiness

Checks ChromaDB and Redis. Returns `200` when both are reachable:

```json
{ "status": "ready", "checks": { "chromadb": "ok", "redis": "ok" } }
```

Returns `503` with the failing check listed if either dependency is down. Docker
Compose waits on this before marking the API healthy.

---

## Tickets

### `POST /api/v1/tickets` — Submit a ticket

**Request:**

```json
{
  "customer_email": "alice@example.com",
  "customer_name": "Alice",
  "raw_message": "I was charged twice for my subscription and want a refund.",
  "channel": "api",
  "attachments": []
}
```

| Field           | Type   | Required | Notes                                |
| --------------- | ------ | -------- | ------------------------------------ |
| `customer_email`| string | yes      | Validated as email, max 254 chars    |
| `customer_name` | string | no       |                                     |
| `raw_message`   | string | yes      | The customer's message (max 100k)    |
| `channel`       | string | no       | `api`, `gmail`, `slack`, `web`, `whatsapp` (default `api`) |
| `attachments`   | array  | no       | List of `{filename, content_type, size}` |

**Responses:**

- `202 Accepted` — ticket queued for processing:
  ```json
  {
    "ticket_id": "TKT-9f2c3e",
    "status": "pending",
    "category": null,
    "priority": null,
    "action": null,
    "draft_response": null,
    "requires_approval": true,
    "created_at": "2026-08-03T10:15:00Z"
  }
  ```
- `400` — validation error (bad email, empty message)
- `429` — rate limited (more than 20 tickets/hour for this customer)
- Duplicate submissions return the existing ticket's status instead of a new one.

> Processing happens in a thread-pool executor. Poll the ticket status endpoint until
> `status` leaves `processing`.

### `GET /api/v1/tickets` — List tickets

Query params: `status` (`pending|in_progress|waiting_approval|approved|sent|escalated|closed`),
`priority` (`critical|high|medium|low`), `category`, `limit` (default 50, max 200),
`offset` (default 0).

```json
{
  "tickets": [
    {
      "ticket_id": "TKT-9f2c3e",
      "customer_email": "alice@example.com",
      "raw_message": "I was charged twice...",
      "category": "refund",
      "priority": "high",
      "status": "pending_approval",
      "created_at": "2026-08-03T10:15:00Z",
      "updated_at": "2026-08-03T10:15:03Z"
    }
  ],
  "total": 1
}
```

### `GET /api/v1/tickets/{ticket_id}` — Get ticket details

Returns the full ticket including the latest agent results (`intent_result`,
`knowledge_result`, `priority_result`, etc.), the generated draft (`response_result`),
and `agent_logs`.

### `GET /api/v1/tickets/{ticket_id}/status` — Poll status

```json
{ "ticket_id": "TKT-9f2c3e", "status": "waiting_approval" }
```

The UI polls this endpoint while the workflow runs.

---

## Approvals

### `GET /api/v1/approvals/pending` — List pending approvals

Returns all tickets in `waiting_approval` status, each with its draft and reasoning:

```json
[
  {
    "ticket_id": "TKT-9f2c3e",
    "customer_email": "alice@example.com",
    "category": "refund",
    "priority": "high",
    "draft_response": "Dear Alice, ...",
    "subject": "Re: refund support request",
    "channel": "api",
    "decision": "human_review",
    "reasoning": "Refund request outside self-serve window",
    "created_at": "2026-08-03T10:15:03Z"
  }
]
```

Both approve and reject share one request body (`ApprovalRequest`):

```json
{
  "approved": true,
  "notes": "optional approver notes",
  "modified_response": "optional edited reply before sending"
}
```

### `POST /api/v1/approvals/{ticket_id}/approve` — Approve & send

`approved` must be `true`. If `modified_response` is provided, it replaces the draft
body before delivery. Delivery happens via the ticket's channel: **Gmail** (if
`channel: gmail` and OAuth is configured), **Slack** (if `channel: slack`), otherwise
the ticket is marked approved/sent without external delivery (the `sent` field tells
you which).

```json
{
  "ticket_id": "TKT-9f2c3e",
  "status": "sent",
  "sent": true
}
```

Status is `sent` when delivery succeeded, `approved` when it did not.

### `POST /api/v1/approvals/{ticket_id}/reject` — Reject

`approved` must be `false`. The ticket returns to `waiting_approval` with the notes
stored, so the team can review and revise the draft.

```json
{
  "ticket_id": "TKT-9f2c3e",
  "status": "waiting_approval",
  "notes": "We need more detail about the second charge"
}
```

---

## Knowledge Base

### `POST /api/v1/knowledge/ingest` — Add a document

```json
{
  "title": "Refund Policy",
  "content": "Customers may request a refund within 30 days...",
  "source": "internal-wiki",
  "category": "refund"
}
```

Chunks and embeds the content into ChromaDB and records a `KnowledgeDocument` row.
Returns `201` with a `doc_id`.

### `GET /api/v1/knowledge/search` — Semantic search

```http
GET /api/v1/knowledge/search?q=how do I reset my password?&n=3
```

| Param | Type | Default | Notes                          |
| ----- | ---- | ------- | ------------------------------ |
| `q`   | str  | —       | Required, min length 3         |
| `n`   | int  | 5       | Result count, 1–20             |

Returns ranked chunks with scores:

```json
{
  "query": "how do I reset my password?",
  "results": [ { "text": "...", "score": 0.82, "document": "Password Reset Guide" } ],
  "count": 3
}
```

### `GET /api/v1/knowledge/documents` — List documents

Query param `limit` (default 50, max 200):

```json
{ "documents": [ { "id": "d-1", "title": "Refund Policy", "source": "internal-wiki" } ] }
```

### `DELETE /api/v1/knowledge/{document_id}` — Delete a document

Removes the document metadata and its chunks from the vector store. `200` on success,
`404` if not found.

---

## File Ingestion

### `POST /api/v1/ingest/file` — Upload a document file

`multipart/form-data` with one `file` field. Supported: **PDF, DOCX, TXT, Markdown,
HTML**. Maximum size: **10 MB** (returns `413` if larger).

Returns `201` with the parsed document ready for the knowledge base, or `400`/`422` on
unsupported or unreadable files.

---

## Customers

### `GET /api/v1/customers` — List customers

Returns all customers, newest first:

```json
[
  {
    "id": 1,
    "email": "alice@example.com",
    "name": "Alice",
    "is_vip": true,
    "subscription_tier": "vip",
    "lifetime_value": 2500,
    "created_at": "2026-08-03T09:00:00Z"
  }
]
```

### `GET /api/v1/customers/{email}/tickets` — Customer ticket history

```json
[
  { "ticket_id": "TKT-9f2c3e", "category": "refund", "priority": "high", "status": "pending_approval", "created_at": "..." }
]
```

### `PATCH /api/v1/customers/{email}` — Update customer

```json
{ "is_vip": true, "subscription_tier": "vip", "lifetime_value": 2500 }
```

---

## Errors

The global exception handler returns a consistent error shape:

```json
{
  "detail": "A human-readable message"
}
```

- `400` — request validation failed
- `404` — resource not found
- `413` — file too large
- `429` — rate limited
- `500` — unexpected error (generic message, no stack traces)

---

## CORS

By default the API allows the UI origin (`http://localhost:8501`). Add origins via the
`ALLOWED_ORIGINS` environment variable (comma-separated) in production.
