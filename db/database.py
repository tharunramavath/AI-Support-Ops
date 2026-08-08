"""
Database layer — SQLAlchemy async models and session factory.
Tables: customers, tickets, agent_run_logs, knowledge_documents
"""
from __future__ import annotations

import asyncio
from datetime import datetime
from typing import AsyncGenerator

from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
)
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, relationship

from config.settings import get_settings


class Base(DeclarativeBase):
    pass


# ─── Models ──────────────────────────────────────────────────────────────────

class Customer(Base):
    __tablename__ = "customers"

    id = Column(Integer, primary_key=True, autoincrement=True)
    email = Column(String(255), unique=True, nullable=False, index=True)
    name = Column(String(255), default="")
    is_vip = Column(Boolean, default=False)
    subscription_tier = Column(String(50), nullable=True)
    lifetime_value = Column(Float, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    tickets = relationship("Ticket", back_populates="customer_rel", lazy="dynamic")


class Ticket(Base):
    __tablename__ = "tickets"

    id = Column(Integer, primary_key=True, autoincrement=True)
    ticket_id = Column(String(20), unique=True, nullable=False, index=True)
    customer_email = Column(
        String(255), ForeignKey("customers.email"), nullable=False, index=True
    )
    customer_name = Column(String(255), default="")
    channel = Column(String(50), default="api")
    raw_message = Column(Text, nullable=False)

    # Classification
    category = Column(String(50), nullable=True)
    priority = Column(String(20), nullable=True)
    status = Column(String(30), default="pending", index=True)

    # Agent outputs (stored as JSON)
    intent_result = Column(JSON, nullable=True)
    knowledge_result = Column(JSON, nullable=True)
    priority_result = Column(JSON, nullable=True)
    policy_result = Column(JSON, nullable=True)
    customer_history_result = Column(JSON, nullable=True)
    decision_result = Column(JSON, nullable=True)
    response_result = Column(JSON, nullable=True)

    # Approval
    human_approved = Column(Boolean, nullable=True)
    approval_notes = Column(Text, default="")
    approved_by = Column(String(255), nullable=True)
    approved_at = Column(DateTime, nullable=True)

    # Delivery
    final_sent = Column(Boolean, default=False)
    sent_at = Column(DateTime, nullable=True)

    # Metadata
    processing_time_ms = Column(Integer, nullable=True)
    langfuse_trace_id = Column(String(255), nullable=True)
    agent_logs = Column(JSON, nullable=True)
    error = Column(Text, nullable=True)

    created_at = Column(DateTime, default=datetime.utcnow, index=True)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    customer_rel = relationship("Customer", back_populates="tickets")


class KnowledgeDocument(Base):
    __tablename__ = "knowledge_documents"

    id = Column(Integer, primary_key=True, autoincrement=True)
    title = Column(String(500), nullable=False)
    content = Column(Text, nullable=False)
    source = Column(String(100), default="manual")
    tags = Column(JSON, default=list)
    chroma_doc_id = Column(String(255), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


# ─── Engine & Session ─────────────────────────────────────────────────────────

def _get_engine():
    settings = get_settings()
    return create_async_engine(
        settings.database_url,
        echo=False,
        pool_pre_ping=True,
        connect_args={"check_same_thread": False}
        if "sqlite" in settings.database_url
        else {},
    )


_engine = None
_session_factory = None


def get_engine():
    global _engine
    if _engine is None:
        _engine = _get_engine()
    return _engine


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    global _session_factory
    if _session_factory is None:
        _session_factory = async_sessionmaker(
            get_engine(), expire_on_commit=False, class_=AsyncSession
        )
    return _session_factory


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """FastAPI dependency for DB sessions."""
    factory = get_session_factory()
    async with factory() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


async def init_db() -> None:
    """Create all tables. Call once at startup."""
    import os
    os.makedirs("./data", exist_ok=True)
    engine = get_engine()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all, checkfirst=True)


async def seed_demo_data() -> None:
    """Insert demo customers and knowledge docs for testing."""
    from sqlalchemy import select

    from agents.knowledge_agent import ingest_document

    factory = get_session_factory()
    async with factory() as session:
        # Demo customers
        demo_customers = [
            Customer(
                email="alice@example.com",
                name="Alice Johnson",
                is_vip=True,
                subscription_tier="enterprise",
                lifetime_value=15000.0,
            ),
            Customer(
                email="bob@example.com",
                name="Bob Smith",
                is_vip=False,
                subscription_tier="pro",
                lifetime_value=2400.0,
            ),
            Customer(
                email="carol@example.com",
                name="Carol Williams",
                is_vip=False,
                subscription_tier="starter",
                lifetime_value=480.0,
            ),
        ]

        for c in demo_customers:
            existing = await session.execute(
                select(Customer).where(Customer.email == c.email)
            )
            if not existing.scalar_one_or_none():
                session.add(c)

        await session.commit()

    # Demo knowledge documents — ingested into ChromaDB (vector store) and
    # recorded in SQLite so the knowledge/documents endpoints stay consistent
    # with the vector store. Idempotent: a title already present is skipped.
    demo_docs = [
        {
            "title": "Refund Policy",
            "content": """Our refund policy allows customers to request a full refund within 30 days
of purchase, no questions asked. Between 30 and 90 days, we offer a 50% partial refund.
After 90 days, refunds are only issued for defective products.

To request a refund, customers should email support with their order number and reason.
Refunds are processed within 5-7 business days to the original payment method.

VIP and Enterprise customers receive extended refund windows: 60 days for full refunds
and 120 days for partial refunds.""",
            "source": "policy",
            "tags": ["refund", "billing"],
        },
        {
            "title": "Password Reset Guide",
            "content": """To reset your password:
1. Go to the login page and click 'Forgot Password'
2. Enter your registered email address
3. Check your inbox for the password reset email (may take up to 5 minutes)
4. Click the link in the email — it expires in 24 hours
5. Enter and confirm your new password

If you don't receive the email, check your spam folder.
If the problem persists, contact support with your account email.""",
            "source": "faq",
            "tags": ["technical", "account"],
        },
        {
            "title": "API Rate Limits",
            "content": """Our API enforces the following rate limits:
- Free tier: 100 requests per minute
- Pro tier: 1,000 requests per minute
- Enterprise tier: 10,000 requests per minute

Rate limit headers are included in every response:
X-RateLimit-Limit, X-RateLimit-Remaining, X-RateLimit-Reset

When you exceed the limit, you receive a 429 Too Many Requests response.
Implement exponential backoff with jitter for retrying rate-limited requests.""",
            "source": "documentation",
            "tags": ["technical", "api"],
        },
        {
            "title": "Subscription Plans",
            "content": """We offer three subscription plans:

Starter ($19/month):
- Up to 5 users
- 10GB storage
- Email support
- 99.5% uptime SLA

Pro ($79/month):
- Up to 25 users
- 100GB storage
- Priority email + chat support
- 99.9% uptime SLA

Enterprise (Custom pricing):
- Unlimited users
- Custom storage
- Dedicated support manager
- 99.99% uptime SLA
- Custom SLA agreements

All plans include a 14-day free trial. Cancel anytime.""",
            "source": "sales",
            "tags": ["billing", "sales"],
        },
    ]

    async with factory() as session:
        for doc in demo_docs:
            existing_doc = await session.execute(
                select(KnowledgeDocument).where(KnowledgeDocument.title == doc["title"])
            )
            if not existing_doc.scalar_one_or_none():
                doc_id = await asyncio.to_thread(
                    ingest_document,
                    title=doc["title"],
                    content=doc["content"],
                    source=doc["source"],
                    tags=doc["tags"],
                )
                session.add(
                    KnowledgeDocument(
                        title=doc["title"],
                        content=doc["content"],
                        source=doc["source"],
                        tags=doc["tags"],
                        chroma_doc_id=doc_id,
                    )
                )
        await session.commit()


from functools import lru_cache
from sqlalchemy import create_engine, text

_sync_engine = None

def get_sync_engine():
    """
    Build a single reusable synchronous engine.
    Cached so we don't create a new engine (and connection pool) on every lookup.
    """
    global _sync_engine
    if _sync_engine is None:
        settings = get_settings()
        db_url = settings.database_url.replace("+aiosqlite", "").replace("+asyncpg", "+psycopg2")
        connect_args = {"check_same_thread": False} if "sqlite" in db_url else {}
        _sync_engine = create_engine(db_url, connect_args=connect_args)
    return _sync_engine


def fetch_customer_data_sync(customer_email: str) -> dict:
    """
    Fetch customer data from the database synchronously.
    Returns a dict with ticket history and account metadata.
    """
    engine = get_sync_engine()

    data = {
        "customer_id": None,
        "is_vip": False,
        "total_tickets": 0,
        "open_tickets": 0,
        "previous_issues": [],
        "subscription_tier": None,
        "lifetime_value": None,
    }

    try:
        with engine.connect() as conn:
            # Customer record
            row = conn.execute(
                text(
                    "SELECT id, is_vip, subscription_tier, lifetime_value "
                    "FROM customers WHERE email = :email"
                ),
                {"email": customer_email},
            ).fetchone()

            if row:
                data["customer_id"] = str(row[0])
                data["is_vip"] = bool(row[1])
                data["subscription_tier"] = row[2]
                data["lifetime_value"] = row[3]

                # Ticket history
                ticket_rows = conn.execute(
                    text(
                        "SELECT status, category, created_at "
                        "FROM tickets WHERE customer_email = :email "
                        "ORDER BY created_at DESC LIMIT 20"
                    ),
                    {"email": customer_email},
                ).fetchall()

                data["total_tickets"] = len(ticket_rows)
                data["open_tickets"] = sum(
                    1
                    for r in ticket_rows
                    if r[0] not in ("closed", "sent")
                )
                data["previous_issues"] = list(
                    {r[1] for r in ticket_rows if r[1]}
                )[:10]

    except Exception as exc:
        import structlog
        db_log = structlog.get_logger(__name__)
        db_log.warning("customer_db_lookup_failed", email=customer_email, error=str(exc))

    return data

