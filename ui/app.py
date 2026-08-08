"""
AI Customer Support Operations Center — Streamlit UI.

Tabs:
  1. 📥 Submit Ticket   — manual ticket entry / testing
  2. 🎯 Approval Queue  — tickets awaiting human approval
  3. 📊 Dashboard       — metrics and charts
  4. 📚 Knowledge Base  — manage docs
  5. 👥 Customers       — customer management

Configuration:
  API_BASE  (env)  — base URL of the FastAPI backend (e.g. http://api:8080/api/v1
                     when running under docker-compose). Defaults to the local
                     development URL.
"""
from __future__ import annotations

import os
import time
from typing import Any, Optional

import pandas as pd
import plotly.express as px
import requests
import streamlit as st

# Allow the backend URL to be injected at runtime (docker-compose sets this).
# Falls back to localhost for local development.
API_BASE = os.getenv("API_BASE", "http://localhost:8080/api/v1").rstrip("/")

st.set_page_config(
    page_title="AI Support Ops Center",
    page_icon="🤖",
    layout="wide",
    initial_sidebar_state="expanded",
)

# ─── Custom CSS ──────────────────────────────────────────────────────────────
st.markdown(
    """
<style>
.metric-card {
    background: #1E1E2E;
    border-radius: 12px;
    padding: 20px;
    border-left: 4px solid #7C3AED;
}
.priority-critical { color: #EF4444; font-weight: bold; }
.priority-high { color: #F97316; font-weight: bold; }
.priority-medium { color: #EAB308; font-weight: bold; }
.priority-low { color: #22C55E; font-weight: bold; }
.status-badge {
    display: inline-block;
    padding: 2px 10px;
    border-radius: 20px;
    font-size: 0.8em;
    font-weight: bold;
}
.agent-log-entry {
    background: #1a1a2e;
    border-radius: 6px;
    padding: 8px 12px;
    margin: 4px 0;
    font-size: 0.85em;
}
</style>
""",
    unsafe_allow_html=True,
)


# ─── Helpers ─────────────────────────────────────────────────────────────────

def api_get(path: str, params: dict | None = None) -> Optional[Any]:
    try:
        r = requests.get(f"{API_BASE}{path}", params=params, timeout=10)
        r.raise_for_status()
        return r.json()
    except Exception as e:
        st.error(f"API error: {e}")
        return None


@st.cache_data(ttl=5, show_spinner=False)
def get_pending_approvals_cached() -> list:
    return api_get("/approvals/pending") or []


@st.cache_data(ttl=5, show_spinner=False)
def get_tickets_cached(limit: int = 200) -> list:
    return api_get("/tickets", params={"limit": limit}) or []


@st.cache_data(ttl=5, show_spinner=False)
def get_knowledge_documents_cached() -> list:
    return api_get("/knowledge/documents") or []


@st.cache_data(ttl=5, show_spinner=False)
def get_customers_cached() -> list:
    return api_get("/customers") or []


def api_post(path: str, data: dict) -> Optional[Any]:
    try:
        r = requests.post(f"{API_BASE}{path}", json=data, timeout=30)
        r.raise_for_status()
        st.cache_data.clear()  # Clear cache on mutation
        return r.json()
    except Exception as e:
        st.error(f"API error: {e}")
        return None


def priority_badge(p: str) -> str:
    colours = {"critical": "🔴", "high": "🟠", "medium": "🟡", "low": "🟢"}
    return f"{colours.get(p, '⚪')} {p.upper() if p else '—'}"


def status_colour(s: str) -> str:
    colours = {
        "pending": "#6B7280",
        "in_progress": "#3B82F6",
        "waiting_approval": "#F59E0B",
        "approved": "#10B981",
        "sent": "#10B981",
        "escalated": "#EF4444",
        "error": "#EF4444",
    }
    return colours.get(s, "#9CA3AF")


def poll_ticket(ticket_id: str, max_wait: int = 120) -> dict | None:
    """Poll ticket status until processing completes or timeout."""
    progress = st.progress(0, text="🤖 Agents processing your ticket...")
    start = time.time()
    for i in range(max_wait * 2):
        time.sleep(0.5)
        elapsed = time.time() - start
        pct = min(int((elapsed / max_wait) * 100), 95)
        progress.progress(pct, text=f"🤖 Processing... ({int(elapsed)}s)")

        result = api_get(f"/tickets/{ticket_id}/status")
        if result and result.get("status") not in ("pending", "in_progress", None):
            progress.progress(100, text="✅ Complete!")
            time.sleep(0.3)
            progress.empty()
            return result

    progress.empty()
    return None


# ─── Sidebar ─────────────────────────────────────────────────────────────────

with st.sidebar:
    st.title("🤖 Support Ops")
    st.caption("AI Operations Center")
    st.divider()

    pending = get_pending_approvals_cached()
    st.metric("Pending Approvals", len(pending))

    all_tickets = get_tickets_cached()
    df_all = pd.DataFrame(all_tickets) if all_tickets else pd.DataFrame()

    if not df_all.empty:
        st.metric("Total Tickets", len(df_all))
        critical_count = (df_all.get("priority", pd.Series()) == "critical").sum()
        if critical_count > 0:
            st.error(f"🚨 {critical_count} CRITICAL ticket(s)!")

    st.divider()
    if st.button("🔄 Refresh All", use_container_width=True):
        st.cache_data.clear()
        st.rerun()


# ─── Tabs ─────────────────────────────────────────────────────────────────────

def _render_ticket_result(result: dict):
    """Render full ticket processing result."""
    st.divider()
    st.subheader("🤖 Agent Processing Results")

    # Summary row
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Category", (result.get("category") or "—").upper())
    pr = (result.get("priority_result") or {}).get("priority", "—")
    c2.metric("Priority", priority_badge(pr))
    dr = (result.get("decision_result") or {})
    c3.metric("Decision", dr.get("action", "—"))
    c4.metric("⏱ Time", f"{result.get('processing_time_ms', 0)}ms")

    # Response draft
    rr = result.get("response_result") or {}
    if rr.get("body"):
        st.subheader("📝 Draft Response")
        if rr.get("subject"):
            st.caption(f"Subject: {rr['subject']}")
        st.text_area("Response draft", value=rr["body"], height=200, disabled=True)
        if rr.get("requires_human_approval"):
            st.warning("⏳ This response requires human approval before sending.")
        else:
            st.success("✅ This response can be sent automatically.")

    # Agent logs accordion
    with st.expander("🔍 Agent Execution Trace"):
        for log_entry in result.get("agent_logs") or []:
            agent = log_entry.get("agent", "unknown")
            icon = {
                "dispatcher": "📡",
                "intent": "🧠",
                "knowledge": "📚",
                "priority": "⚡",
                "policy": "📋",
                "customer_history": "👤",
                "decision": "🎯",
                "response": "✍️",
            }.get(agent, "🔧")
            cols = st.columns([1, 5])
            cols[0].markdown(f"**{icon} {agent}**")
            details = {k: v for k, v in log_entry.items() if k != "agent"}
            cols[1].json(details, expanded=False)

    # Raw state (dev mode)
    with st.expander("🔧 Raw State (Debug)"):
        st.json(result, expanded=False)


tabs = st.tabs([
    "📥 Submit Ticket",
    "🎯 Approval Queue",
    "📊 Dashboard",
    "📚 Knowledge Base",
    "👥 Customers",
])

# ════════════════════════════════════════════════════════════════
# TAB 1 — Submit Ticket
# ════════════════════════════════════════════════════════════════
with tabs[0]:
    st.header("Submit Support Ticket")
    st.caption("Simulate an inbound support request through all AI agents")

    col1, col2 = st.columns([2, 1])
    with col1:
        customer_email = st.text_input("Customer Email", value="test@example.com")
        customer_name = st.text_input("Customer Name", value="Test Customer")
    with col2:
        channel = st.selectbox(
            "Channel",
            ["api", "gmail", "slack", "whatsapp", "website", "form"],
        )

    message = st.text_area(
        "Support Message",
        height=180,
        placeholder="Type the customer's support message here...",
        value="I was charged twice this month for my subscription. "
              "This is really frustrating and I need a full refund immediately. "
              "My order number is ORD-2024-8823.",
    )

    # Quick test scenarios
    st.subheader("📝 Quick Test Scenarios")
    scenarios = {
        "💳 Billing Complaint": "I was charged $199 twice this month! This is unacceptable. I need an immediate refund and explanation. My account is premium@corp.com",
        "🐛 Technical Bug": "Your API keeps returning 500 errors when I POST to /v1/users. It worked fine last week. Here's my error: {'error': 'internal server error', 'code': 500}",
        "💰 Refund Request": "I want to cancel my subscription and get a refund for the current month. I signed up 15 days ago and haven't used the product at all.",
        "🔐 Security Issue": "I think someone has accessed my account without my permission. I see login attempts from locations I've never been to. This is urgent!",
        "❓ Password Reset": "I forgot my password and the reset email is not arriving. I've checked spam. My email is user@test.com",
    }

    cols = st.columns(len(scenarios))
    for col, (label, text) in zip(cols, scenarios.items()):
        if col.button(label, use_container_width=True):
            st.session_state["quick_message"] = text

    if "quick_message" in st.session_state:
        message = st.session_state.pop("quick_message")
        st.rerun()

    if st.button("🚀 Submit Ticket", type="primary", use_container_width=True):
        if not message.strip():
            st.warning("Please enter a support message.")
        else:
            payload = {
                "raw_message": message,
                "customer_email": customer_email,
                "customer_name": customer_name,
                "channel": channel,
                "attachments": [],
            }
            with st.spinner("Submitting..."):
                resp = api_post("/tickets", payload)

            if resp:
                ticket_id = resp["ticket_id"]
                st.success(f"Ticket created: **{ticket_id}**")

                result = poll_ticket(ticket_id)
                if result:
                    _render_ticket_result(result)
                else:
                    st.warning("Processing is taking longer than expected. Check the queue.")


# ════════════════════════════════════════════════════════════════
# TAB 2 — Approval Queue
# ════════════════════════════════════════════════════════════════
with tabs[1]:
    st.header("🎯 Human Approval Queue")

    pending_list = get_pending_approvals_cached()

    if not pending_list:
        st.info("✅ No tickets awaiting approval. Great job, team!")
    else:
        st.warning(f"**{len(pending_list)} ticket(s) require your review**")

        for ticket in pending_list:
            tid = ticket["ticket_id"]
            with st.expander(
                f"[{priority_badge(ticket.get('priority',''))}] {tid} — "
                f"{ticket.get('customer_email','')} — {ticket.get('category','').upper()}",
                expanded=False,
            ):
                col1, col2 = st.columns([1, 1])
                with col1:
                    st.markdown(f"**Channel:** {ticket.get('channel','')}")
                    st.markdown(f"**Decision:** `{ticket.get('decision','')}`")
                    st.markdown(f"**Reasoning:** {ticket.get('reasoning','')}")

                with col2:
                    st.markdown("**Draft Response:**")
                    draft = st.text_area(
                        "Edit before approving",
                        value=ticket.get("draft_response", ""),
                        height=200,
                        key=f"draft_{tid}",
                    )

                notes = st.text_input("Approval notes (optional)", key=f"notes_{tid}")

                col_a, col_b = st.columns(2)
                if col_a.button("✅ Approve & Send", key=f"approve_{tid}", type="primary"):
                    result = api_post(
                        f"/approvals/{tid}/approve",
                        {
                            "ticket_id": tid,
                            "approved": True,
                            "notes": notes,
                            "modified_response": draft
                            if draft != ticket.get("draft_response")
                            else None,
                        },
                    )
                    if result:
                        st.success(f"Ticket {tid} approved and sent!")
                        st.rerun()

                if col_b.button("❌ Reject", key=f"reject_{tid}"):
                    result = api_post(
                        f"/approvals/{tid}/reject",
                        {"ticket_id": tid, "approved": False, "notes": notes},
                    )
                    if result:
                        st.info(f"Ticket {tid} rejected.")
                        st.rerun()


# ════════════════════════════════════════════════════════════════
# TAB 3 — Dashboard
# ════════════════════════════════════════════════════════════════
with tabs[2]:
    st.header("📊 Operations Dashboard")

    if df_all.empty:
        st.info("No ticket data yet. Submit some tickets first!")
    else:
        # KPI row
        c1, c2, c3, c4, c5 = st.columns(5)
        c1.metric("Total", len(df_all))
        c2.metric("Pending Approval", len([t for t in all_tickets if t.get("status") == "waiting_approval"]))
        c3.metric("Sent", len([t for t in all_tickets if t.get("status") == "sent"]))
        c4.metric("Escalated", len([t for t in all_tickets if t.get("status") == "escalated"]))
        avg_ms = df_all["processing_time_ms"].mean() if "processing_time_ms" in df_all.columns else 0
        c5.metric("Avg Processing", f"{avg_ms/1000:.1f}s")

        st.divider()
        col1, col2 = st.columns(2)

        with col1:
            if "category" in df_all.columns:
                cat_counts = df_all["category"].value_counts().reset_index()
                cat_counts.columns = ["Category", "Count"]
                fig = px.pie(
                    cat_counts,
                    values="Count",
                    names="Category",
                    title="Tickets by Category",
                    color_discrete_sequence=px.colors.qualitative.Set3,
                )
                st.plotly_chart(fig, use_container_width=True)

        with col2:
            if "priority" in df_all.columns:
                pri_counts = df_all["priority"].value_counts().reset_index()
                pri_counts.columns = ["Priority", "Count"]
                colour_map = {
                    "critical": "#EF4444",
                    "high": "#F97316",
                    "medium": "#EAB308",
                    "low": "#22C55E",
                }
                fig2 = px.bar(
                    pri_counts,
                    x="Priority",
                    y="Count",
                    title="Tickets by Priority",
                    color="Priority",
                    color_discrete_map=colour_map,
                )
                st.plotly_chart(fig2, use_container_width=True)

        if "status" in df_all.columns:
            status_counts = df_all["status"].value_counts().reset_index()
            status_counts.columns = ["Status", "Count"]
            fig3 = px.bar(
                status_counts,
                x="Status",
                y="Count",
                title="Ticket Status Distribution",
                color="Count",
                color_continuous_scale="Viridis",
            )
            st.plotly_chart(fig3, use_container_width=True)

        st.subheader("Recent Tickets")
        display_cols = ["ticket_id", "customer_email", "category", "priority", "status", "created_at"]
        available = [c for c in display_cols if c in df_all.columns]
        st.dataframe(df_all[available].head(50), use_container_width=True)


# ════════════════════════════════════════════════════════════════
# TAB 4 — Knowledge Base
# ════════════════════════════════════════════════════════════════
with tabs[3]:
    st.header("📚 Knowledge Base Management")

    sub1, sub2 = st.tabs(["Add Document", "Search & Browse"])

    with sub1:
        st.subheader("Add Document")
        mode = st.radio("Input mode", ["Text", "File Upload"], horizontal=True)

        if mode == "Text":
            title = st.text_input("Document Title")
            source = st.selectbox("Source", ["faq", "policy", "documentation", "sales", "manual"])
            tags_input = st.text_input("Tags (comma-separated)", placeholder="billing, refund, policy")
            content = st.text_area("Content", height=300)

            if st.button("📤 Ingest Document", type="primary"):
                if title and content:
                    result = api_post(
                        "/knowledge/ingest",
                        {
                            "title": title,
                            "content": content,
                            "source": source,
                            "tags": [t.strip() for t in tags_input.split(",") if t.strip()],
                        },
                    )
                    if result:
                        st.success(f"Document '{title}' ingested successfully!")
                else:
                    st.warning("Please provide a title and content.")

        else:  # File upload
            title = st.text_input("Document Title")
            source = st.selectbox("Source", ["faq", "policy", "documentation", "manual"])
            tags_input = st.text_input("Tags (comma-separated)")
            uploaded = st.file_uploader("Upload file", type=["pdf", "txt", "docx", "md"])

            if st.button("📤 Upload & Ingest", type="primary") and uploaded:
                import requests as req
                files = {"file": (uploaded.name, uploaded.getvalue(), uploaded.type)}
                data = {"title": title or uploaded.name, "source": source, "tags": tags_input}
                try:
                    r = req.post(f"{API_BASE}/ingest/file", files=files, data=data, timeout=60)
                    if r.ok:
                        st.success(f"File ingested: {r.json()}")
                    else:
                        st.error(f"Error: {r.text}")
                except Exception as e:
                    st.error(str(e))

    with sub2:
        st.subheader("Semantic Search")
        query = st.text_input("Search the knowledge base", placeholder="How do I reset my password?")
        if query:
            results = api_get("/knowledge/search", params={"q": query, "n": 5})
            if results and results.get("results"):
                for r in results["results"]:
                    with st.expander(
                        f"📄 {r['title']} — relevance: {r['relevance']:.2f}", expanded=True
                    ):
                        st.text(r["content"][:500] + ("..." if len(r["content"]) > 500 else ""))
            else:
                st.info("No results found.")

        st.subheader("All Documents")
        docs = get_knowledge_documents_cached()
        if docs:
            st.dataframe(
                pd.DataFrame(docs)[["id", "title", "source", "tags", "created_at"]],
                use_container_width=True,
            )


# ════════════════════════════════════════════════════════════════
# TAB 5 — Customers
# ════════════════════════════════════════════════════════════════
with tabs[4]:
    st.header("👥 Customer Management")

    customers = get_customers_cached()
    if customers:
        df_cust = pd.DataFrame(customers)
        st.dataframe(df_cust, use_container_width=True)

        st.subheader("Customer History")
        email = st.text_input("Enter customer email to view ticket history")
        if email:
            history = api_get(f"/customers/{email}/tickets")
            if history:
                st.dataframe(pd.DataFrame(history), use_container_width=True)
            else:
                st.info("No tickets found for this customer.")

        st.subheader("Update Customer")
        c1, c2 = st.columns(2)
        upd_email = c1.selectbox("Select customer", [c["email"] for c in customers])
        is_vip = c2.checkbox("Mark as VIP")
        tier = c1.selectbox("Subscription tier", ["starter", "pro", "enterprise"])
        ltv = c2.number_input("Lifetime value ($)", min_value=0.0)

        if st.button("Update Customer"):
            result = requests.patch(
                f"{API_BASE}/customers/{upd_email}",
                json={"is_vip": is_vip, "subscription_tier": tier, "lifetime_value": ltv},
                timeout=10,
            )
            if result.ok:
                st.cache_data.clear()
                st.success("Customer updated!")
                st.rerun()
    else:
        st.info("No customers yet.")
