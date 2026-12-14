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
{ "status": "ok", "company": "Acme Corp" }
```

### `GET /health/ready` — Readiness

`200` with `{"status": "ready"}` when ChromaDB and Redis are reachable. Otherwise `503`:

```json
{ "status": "not_ready", "dependencies": ["redis: <error>"] }
```

Without Redis the API still works; only readiness reports it.

---

## Tickets

### `POST /api/v1/tickets` — Submit a ticket

```json
{
  "customer_email": "alice@example.com",
  "customer_name": "Alice",
  "raw_message": "How do I reset my password?",
  "channel": "api"
}
```

| Field | Required | Notes |
| --- | --- | --- |
| `customer_email` | yes | |
| `customer_name` | no | |
| `raw_message` | yes | 1–50,000 characters |
| `channel` | no | `api` (default), `gmail`, `slack`, `whatsapp`, `website`, `form` |

Returns `202` with `ticket_id` and `status: "pending"`. `429` after 20 messages per hour
for one customer, and an identical message within 5 minutes returns the existing ticket
(both need Redis). `422` for invalid input.

### `POST /api/v1/tickets/{ticket_id}/messages` — Customer follow-up

```json
{ "message": "The reset email never arrived." }
```

Runs the workflow again with the conversation as context. Returns `202`, `404` for an
unknown ticket, or `409` while the previous message is still processing.

### `GET /api/v1/tickets/{ticket_id}/messages` — Conversation

```json
[
  { "role": "customer", "content": "How do I reset my password?" },
  { "role": "agent", "content": "Hi Alice, ..." }
]
```

Agent entries are replies that were approved or auto-replied.

### `GET /api/v1/tickets` — List tickets

Query parameters: `status`, `priority`, `category`, `limit` (default 50, max 200),
`offset`. Returns a JSON array of tickets.

Statuses: `pending`, `waiting_approval`, `escalated`, `approved`, `sent`, `error`.

### `GET /api/v1/tickets/{ticket_id}` — Ticket details

Includes `intent_result`, `priority_result`, `knowledge_result` (citations and whether
they were verified), `policy_result`, `decision_result`, `response_result` and
`agent_logs`.

### `GET /api/v1/tickets/{ticket_id}/status` — Poll status

Returns the cached workflow state, or the ticket record when there is no cache.

---

## Approvals

### `GET /api/v1/approvals/pending`

Tickets in `waiting_approval` or `escalated`, each with `ticket_id`, `customer_email`,
`category`, `priority`, `draft_response`, `subject`, `channel`, `decision`, `reasoning`
and `created_at`.

### `POST /api/v1/approvals/{ticket_id}/approve`

```json
{ "ticket_id": "TKT-1A2B3C4D", "approved": true, "notes": "", "modified_response": null }
```

`modified_response` replaces the draft. Only Gmail tickets are actually delivered; the
response's `sent` field says which happened, and `status` is `sent` or `approved`.
`400` if the ticket is not awaiting approval.

### `POST /api/v1/approvals/{ticket_id}/reject`

Same body with `approved: false`. The notes are stored and the ticket stays in the queue.

---

## Knowledge Base

### `POST /api/v1/knowledge/ingest` — Add a document

```json
{ "title": "Refund Policy", "content": "...", "source": "policy", "tags": ["refund"] }
```

Returns `201` with `doc_id`. Re-ingesting a title replaces its chunks.

### `GET /api/v1/knowledge/search?q=...&n=5` — Hybrid search

BM25 and embeddings with rank fusion (no LLM reranking). `q` needs at least 3
characters; `n` is 1–20. Each result has `id`, `title`, `content`, `source`, `score`
and `relevance`.

### `GET /api/v1/knowledge/documents`

Array of `id`, `title`, `source`, `tags`, `created_at`.

### `DELETE /api/v1/knowledge/{id}`

Removes the record and its chunks. `204`, or `404`.

---

## File Ingestion

### `POST /api/v1/ingest/file`

`multipart/form-data` with `file` and `title`, plus optional `source` and `tags`
(comma-separated). PDF, DOCX, TXT, Markdown or HTML up to 10 MB. Returns `201`; `413`
too large, `415` unsupported type, `400` if no text could be extracted.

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
    "subscription_tier": "enterprise",
    "lifetime_value": 2500,
    "created_at": "2026-08-03T09:00:00Z"
  }
]
```

### `GET /api/v1/customers/{email}/tickets` — Customer ticket history

```json
[
  { "ticket_id": "TKT-9f2c3e", "category": "refund", "priority": "high", "status": "waiting_approval", "created_at": "..." }
]
```

### `PATCH /api/v1/customers/{email}` — Update customer

```json
{ "is_vip": true, "subscription_tier": "enterprise", "lifetime_value": 2500 }
```

---

## Errors

The global exception handler returns a consistent error shape:

```json
{
  "detail": "A human-readable message"
}
```

- `400` — the action is not allowed in the ticket's current state
- `422` — request validation failed
- `404` — resource not found
- `413` — file too large
- `429` — rate limited
- `500` — unexpected error (generic message, no stack traces)

---

## CORS

By default the API allows the UI origin (`http://localhost:8501`). Add origins via the
`ALLOWED_ORIGINS` environment variable (comma-separated) in production.
