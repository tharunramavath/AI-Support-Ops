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
{"event": "workflow_complete", "ticket_id": "TKT-9f2c3e", "action": "human_review",
 "priority": "high", "category": "refund", "duration_ms": 3421}
```

### Key events logged

| Event | Where | What to watch for |
| ----- | ----- | ----------------- |
| `ticket_received` | `tickets.py` | inbound volume per channel |
| `workflow_complete` | `tickets.py` | action distribution, p95 duration |
| `agent_completed` / `agent_failed` | `graph.py` | per-agent failures → the degradation path |
| `llm_fallback` | `llm_factory.py` | rate-limit/errors on primary provider |
| `redis_unavailable` | `db/cache.py` | fail-open warnings |
| `chroma_unavailable` | `knowledge_agent.py` | vector store degraded → more human_review |
| `approval_*` | `approvals.py` | approver decisions, edit rates |
| `gmail_*` | `tools/gmail_client.py` | poller sync results |

### Alerting ideas

- `agent_failed` count spikes → prompts or provider are unhealthy.
- `llm_fallback` rate > 5% → primary provider quota / latency problem.
- `human_review` share > 50% → KB coverage gap or policies too strict.
- `workflow_complete` p95 > 15s → LLM latency, upstream timeouts.

---

## LLM Tracing (Langfuse)

[Langfuse](https://langfuse.com) (or any OpenTelemetry LLM trace backend) gives you
per-ticket traces showing each agent's LLM call, latency, token cost, and the final
decision.

- Set `LANGFUSE_PUBLIC_KEY` and `LANGFUSE_SECRET_KEY` (plus `LANGFUSE_HOST` if
  self-hosted) to enable tracing.
- When unset, the tracer **auto-disables** and the system runs identically with zero
  overhead. No code changes required to toggle it.

`monitoring/tracer.py` exposes a `get_trace_context()` helper that agents can use to
annotate traces with ticket IDs and agent names.

---

## Health Probes

| Endpoint | Purpose | Behaviour |
| -------- | ------- | --------- |
| `GET /health`        | Liveness  | Always `200` while the process is up |
| `GET /health/ready`  | Readiness | `200` only when ChromaDB + Redis are reachable; `503` otherwise with `{"checks": {...}}` |

Docker Compose uses `/health/ready` as the API's healthcheck, so a degraded dependency
prevents load balancers from routing traffic to it. **Note**: the readiness gate only
checks the two stateful dependencies — the LLM provider is intentionally *not* gated,
since the system degrades gracefully when the LLM is down.

---

## UI Observability

The Streamlit operations center shows, per ticket:

- Live status while the workflow runs (polls `/status`)
- The generated draft with the decision agent's **reasoning**
- The **evidence** tab listing KB chunks retrieved for the answer
- `agent_logs` for debugging any step

---

## Cost Monitoring

- LLM token usage is visible per trace in Langfuse.
- Set spend alerts on the provider consoles (Gemini quota + Groq usage).
- The Decision Agent minimises cost by keeping knowledge answers grounded and
  skipping the Response Agent entirely for `human_review` tickets.
