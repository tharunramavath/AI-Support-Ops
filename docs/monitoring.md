# Monitoring & Observability

The system is observable in three layers: **structured logs**, **optional LLM
tracing**, and **health/readiness probes**.

---

## Structured Logging

Logging uses `structlog`. Every log line is key-value pairs, so you can parse, filter,
and alert on it.

### Configuration

| Env var      | Values           | Default  | Effect                          |
| ------------ | ---------------- | -------- | ------------------------------- |
| `LOG_LEVEL`  | `DEBUG..CRITICAL`| `INFO`   | Minimum level emitted           |
| `LOG_FORMAT` | `json` / `pretty`| `pretty` | `json` = machine-parseable lines |

Set `LOG_FORMAT=json` in production so logs can be shipped to a collector (CloudWatch,
Loki, ELK) and queried:

```bash
{"event": "workflow_complete", "ticket_id": "TKT-1A2B3C4D",
 "status": "waiting_approval", "elapsed_ms": 2031}
```

### Key events logged

| Event | Where | What to watch for |
| --- | --- | --- |
| `ticket_submitted` | `api/routers/tickets.py` | inbound volume |
| `workflow_complete` | `agents/graph.py` | final status and `elapsed_ms` |
| `llm_call_ok` | `agents/llm.py` | model, latency, tokens |
| `llm_call_failed` | `agents/llm.py` | rate limits and errors; the next model is tried |
| `triage_failed`, `resolution_failed`, `grounding_check_failed` | `agents/nodes.py` | the ticket goes to human review |
| `retrieval_failed`, `rerank_failed` | `agents/nodes.py`, `retrieval/search.py` | no auto-reply without good retrieval |
| `cache_write_failed`, `cache_read_failed` | `db/cache.py` | Redis is down; the API carries on |
| `ticket_approved`, `ticket_rejected` | `api/routers/approvals.py` | approver decisions |

### Alerting ideas

- `llm_call_failed` above 5% of calls: quota or provider problem.
- `human_review` share above 50%: knowledge base gap or policies too strict.
- `workflow_complete` p95 above 5s: rate limiting or slow provider.

---

## LLM Tracing (Langfuse)

[Langfuse](https://langfuse.com) (or any OpenTelemetry LLM trace backend) gives you
per-ticket traces showing each agent's LLM call, latency, token cost, and the final
decision.

- Set `LANGFUSE_PUBLIC_KEY` and `LANGFUSE_SECRET_KEY` (plus `LANGFUSE_HOST` if
  self-hosted) to enable tracing.
- When unset, the tracer **auto-disables** and the system runs identically with zero
  overhead. No code changes required to toggle it.

Each workflow step is a span, with the model calls nested inside it.

---

## Health Probes

| Endpoint | Purpose | Behaviour |
| -------- | ------- | --------- |
| `GET /health`        | Liveness  | Always `200` while the process is up |
| `GET /health/ready`  | Readiness | `200` only when ChromaDB + Redis are reachable; `503` otherwise with `{"status": "not_ready", "dependencies": [...]}` |

Docker Compose uses `/health/ready` as the API's healthcheck, so a degraded dependency
prevents load balancers from routing traffic to it. **Note**: the readiness gate only
checks the two stateful dependencies — the LLM provider is intentionally *not* gated,
since the system degrades gracefully when the LLM is down.

---

## UI Observability

The Streamlit UI shows the draft, the decision reasoning, each citation with its
verification result, and the step-by-step `agent_logs`.

---

## Cost Monitoring

- Each `llm_call_ok` line carries its token count; Langfuse shows it per ticket.
- A ticket uses at most: triage, rerank, up to 3 resolution calls and a grounding check.
- Escalated tickets use only the triage call.
