# Architecture

## Flow

```
message
   │
load_context      code   account and past tickets (SQLite)
   │
triage            LLM    category, priority, sentiment, risk flags, search query
   │
   ├── risk flag or critical ───────────────────────────────┐
   │                                                        │
retrieve          code+LLM  BM25 + embeddings → fusion → LLM rerank
   │                                                        │
resolve           LLM    drafts a cited reply, may call tools
   │                                                        │
verify            code+LLM  quotes, numbers, grounding      │
   │                                                        │
finalize  ◄─────────────────────────────────────────────────┘
          code   policies.yaml decides: auto-reply / review / escalate /
                 assign engineer / ask for more information
```

The graph is defined in [`agents/graph.py`](../agents/graph.py). Each node in
[`agents/nodes.py`](../agents/nodes.py) returns only the state keys it changes.
See [agents.md](agents.md) for what each step reads and writes.

## Request lifecycle

1. `POST /api/v1/tickets` applies rate limiting and duplicate detection (both need
   Redis, and are skipped without it), saves the ticket and returns `202`.
2. The graph runs in a thread pool, off the event loop.
3. Results are saved to SQLite and cached in Redis for polling.
4. `auto_reply` is delivered at once (Gmail only). `escalated` and
   `waiting_approval` tickets appear in the approval queue.
5. A follow-up (`POST /tickets/{id}/messages`) runs the graph again with the
   conversation as context. A ticket processes one message at a time.

## Persistence

- **SQLite**: customers, tickets, ticket messages (conversation memory), knowledge
  document records. `create_all` adds the message table to an existing database.
- **ChromaDB**: embedded chunks. BM25 reads the same chunks.

## Security model

- Customer text is treated as data. The model classifies and drafts; code decides.
- `auto_reply` is the only action that skips approval, and it must pass every check
  in [agents.md](agents.md#finalize).
- Agent tools are bound to the current ticket's customer.
- There is **no API authentication**. Add it before exposing the service.
