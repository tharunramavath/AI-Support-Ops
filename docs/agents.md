# Workflow steps

Two steps are LLM agents (**triage**, **resolution**). The rest are code.

## load_context
Reads the customer's account and earlier tickets (excluding the current one).
Writes `customer_history_result`.

## triage (LLM)
Returns a schema-validated `Triage`: category, priority, sentiment, intent, risk
flags, requested actions and a search query. Code then adds keyword-detected risk
flags and applies priority floors: risk → critical, billing/refund → at least
medium, angry → at least high, unhappy VIP → one level up (to high at most).
Risky or critical tickets go straight to `finalize`.

## retrieve
BM25 and embedding search (10 candidates each), reciprocal rank fusion, then the LLM
scores the top 8. If reranking fails, the fused order is used and confidence is 0.

## resolution (LLM)
Drafts the reply in at most 3 model calls. Tools:

| Tool | Purpose |
| --- | --- |
| `search_knowledge_base` | search again with a different query |
| `check_refund_eligibility` | refund windows from `policies.yaml` |
| `get_account_summary` | this customer's plan and ticket topics |
| `submit_reply` | final answer: reply, citations, missing information |

## verify
Every citation must quote a retrieved passage verbatim; every number in the reply
must appear in a cited passage, a customer message or a tool result. If that passes and
the answer was found, a second model call judges whether the passages really answer the
question and support every claim. Writes `knowledge_result`. Confidence is the reranker score of the best cited passage.

## finalize
1. Escalation flag or critical priority → `escalate`.
2. Bug, outage or data corruption → `assign_engineer`.
3. Missing information → `ask_more_info`.
4. Otherwise `auto_reply` only if **all** hold, else `human_review`:
   - category and priority are allowed by `auto_resolution_policy`
   - no risk flags and no restricted action requested (account deletion, security
     reset, refund)
   - the documentation answered it, with at least `min_knowledge_confidence`
   - citations verified and the grounding check passed
   - no step failed

If `policies.yaml` cannot be read, nothing is auto-replied.
