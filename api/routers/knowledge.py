"""
Knowledge Base API Router
POST /knowledge/ingest    — Add a document to the knowledge base
GET  /knowledge/search    — Search the knowledge base
GET  /knowledge/documents — List all ingested documents
DELETE /knowledge/{id}    — Remove a document
"""
from __future__ import annotations

import asyncio
import structlog
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from retrieval.search import search
from retrieval.store import delete_document as delete_vector_document
from retrieval.store import ingest_document
from agents.models import KnowledgeDocumentIn
from db.database import KnowledgeDocument, get_db

log = structlog.get_logger(__name__)
router = APIRouter()


@router.post("/ingest", status_code=201)
async def ingest_knowledge_doc(
    payload: KnowledgeDocumentIn,
    db: AsyncSession = Depends(get_db),
):
    """Ingest a document into the vector knowledge base."""
    try:
        doc_id = await asyncio.to_thread(
            ingest_document,
            title=payload.title,
            content=payload.content,
            source=payload.source,
            tags=payload.tags,
        )

        # Save metadata to SQL
        doc = KnowledgeDocument(
            title=payload.title,
            content=payload.content,
            source=payload.source,
            tags=payload.tags,
            chroma_doc_id=doc_id,
        )
        db.add(doc)
        await db.commit()

        log.info("knowledge_doc_ingested", title=payload.title, doc_id=doc_id)
        return {"status": "ingested", "title": payload.title, "doc_id": doc_id}
    except Exception as exc:
        log.error("ingest_failed", error=str(exc))
        raise HTTPException(500, detail=str(exc)) from exc


@router.get("/search")
async def search_knowledge(
    q: str = Query(..., min_length=3),
    n: int = Query(5, ge=1, le=20),
):
    """Search the knowledge base using semantic similarity."""
    try:
        chunks = await asyncio.to_thread(search, q, k=n, mode="hybrid")
        results = [{**c.as_dict(), "relevance": c.score} for c in chunks]
        return {"query": q, "results": results, "count": len(results)}
    except Exception as exc:
        raise HTTPException(500, detail=str(exc)) from exc


@router.get("/documents")
async def list_documents(
    limit: int = Query(50, le=200),
    db: AsyncSession = Depends(get_db),
):
    """List all ingested knowledge documents."""
    result = await db.execute(
        select(KnowledgeDocument)
        .order_by(KnowledgeDocument.created_at.desc())
        .limit(limit)
    )
    docs = result.scalars().all()
    return [
        {
            "id": d.id,
            "title": d.title,
            "source": d.source,
            "tags": d.tags,
            "created_at": d.created_at.isoformat() if d.created_at else None,
        }
        for d in docs
    ]


@router.delete("/{doc_id}", status_code=204)
async def delete_document(doc_id: int, db: AsyncSession = Depends(get_db)):
    """Remove a document from the knowledge base."""
    result = await db.execute(
        select(KnowledgeDocument).where(KnowledgeDocument.id == doc_id)
    )
    doc = result.scalar_one_or_none()
    if not doc:
        raise HTTPException(404, detail="Document not found")
    # Remove the vectors first so deleted docs stop surfacing in search/RAG.
    await asyncio.to_thread(delete_vector_document, doc.title, doc.chroma_doc_id or "")
    await db.delete(doc)
    await db.commit()
    return None
