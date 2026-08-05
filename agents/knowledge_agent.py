"""
Knowledge Agent — RAG-based documentation retrieval.
Uses ChromaDB for vector storage and sentence-transformers for embeddings.
"""
from __future__ import annotations

import json
import time
from functools import lru_cache
from typing import Any

import structlog

from agents.llm_factory import chat_with_fallback
from agents.models import KnowledgeResult, SupportState
from agents.prompts.system_prompts import KNOWLEDGE_HUMAN, KNOWLEDGE_SYSTEM
from config.settings import get_settings
from langchain_core.messages import HumanMessage, SystemMessage

log = structlog.get_logger(__name__)


@lru_cache(maxsize=1)
def _get_vector_store():
    """
    Build or load the ChromaDB collection.
    Uses a persistent HTTP client connecting to the ChromaDB service.
    Falls back to in-process ephemeral client if the server isn't running.
    """
    import chromadb
    from chromadb.utils.embedding_functions import SentenceTransformerEmbeddingFunction

    settings = get_settings()
    ef = SentenceTransformerEmbeddingFunction(
        model_name=settings.embedding_model,
        device=settings.embedding_device,
    )

    try:
        client = chromadb.HttpClient(
            host=settings.chroma_host,
            port=settings.chroma_port,
        )
        client.heartbeat()  # will raise if not reachable
        log.info("chromadb_http_connected", host=settings.chroma_host)
    except Exception:
        log.warning("chromadb_http_unavailable_using_persistent")
        import os
        os.makedirs("./data/chroma", exist_ok=True)
        client = chromadb.PersistentClient(path="./data/chroma")

    collection = client.get_or_create_collection(
        name=settings.chroma_collection,
        embedding_function=ef,
        metadata={"hnsw:space": "cosine"},
    )
    return collection


def retrieve_context(query: str, n_results: int = 5) -> list[dict[str, Any]]:
    """
    Query the vector store and return the top-k relevant document chunks.
    """
    collection = _get_vector_store()

    if collection.count() == 0:
        log.warning("knowledge_base_empty")
        return []

    results = collection.query(
        query_texts=[query],
        n_results=min(n_results, collection.count()),
        include=["documents", "metadatas", "distances"],
    )

    docs = []
    for doc, meta, dist in zip(
        results["documents"][0],
        results["metadatas"][0],
        results["distances"][0],
    ):
        docs.append(
            {
                "content": doc,
                "title": meta.get("title", "Unknown"),
                "source": meta.get("source", "internal"),
                "relevance": round(1 - dist, 4),  # cosine → similarity
            }
        )

    return docs


def ingest_document(
    title: str,
    content: str,
    source: str = "manual",
    tags: list[str] | None = None,
    doc_id: str | None = None,
) -> str:
    """
    Chunk and embed a document into the knowledge base.
    Returns the document ID.
    """
    import hashlib

    collection = _get_vector_store()
    tags = tags or []

    # Simple chunking: 800 chars with 100-char overlap
    chunk_size = 800
    overlap = 100
    chunks = []
    for i in range(0, len(content), chunk_size - overlap):
        chunk = content[i : i + chunk_size]
        if chunk.strip():
            chunks.append(chunk)

    ids = []
    for idx, chunk in enumerate(chunks):
        chunk_id = (
            doc_id or hashlib.md5(f"{title}{idx}".encode()).hexdigest()
        ) + f"_{idx}"
        collection.upsert(
            ids=[chunk_id],
            documents=[chunk],
            metadatas=[
                {
                    "title": title,
                    "source": source,
                    "tags": ",".join(tags),
                    "chunk_index": idx,
                    "total_chunks": len(chunks),
                }
            ],
        )
        ids.append(chunk_id)

    log.info("document_ingested", title=title, chunks=len(chunks))
    return ids[0] if ids else ""


def delete_document(title: str, doc_id: str = "") -> None:
    """
    Remove all vector chunks for a document from the knowledge base.

    Chunk IDs are derived from the doc_id (or a hash of the title), so chunks
    are located by metadata title and deleted together.
    """
    try:
        collection = _get_vector_store()
        result = collection.get(where={"title": title}, include=[])
        ids = (result or {}).get("ids", [])
        if ids:
            collection.delete(ids=ids)
        log.info(
            "document_deleted_from_vectors",
            title=title,
            doc_id=doc_id,
            chunks=len(ids),
        )
    except Exception as exc:
        log.warning("vector_delete_failed", title=title, doc_id=doc_id, error=str(exc))


def knowledge_agent(state: SupportState) -> SupportState:
    """
    Retrieves relevant documentation and synthesises an answer.
    Writes: state['knowledge_result']
    """
    start = time.perf_counter()
    settings = get_settings()

    try:
        query = (
            f"{state.get('category', '')} {state.get('raw_message', '')}"
        ).strip()

        retrieved = retrieve_context(query, n_results=5)

        context_text = "\n\n---\n\n".join(
            f"[{d['title']}] (relevance: {d['relevance']})\n{d['content']}"
            for d in retrieved
        )

        if not context_text:
            context_text = "No relevant documentation found."

        messages = [
            SystemMessage(
                content=KNOWLEDGE_SYSTEM.format(company_name=settings.company_name)
            ),
            HumanMessage(
                content=KNOWLEDGE_HUMAN.format(
                    category=state.get("category", "unknown"),
                    message=state.get("raw_message", ""),
                    context=context_text,
                )
            ),
        ]

        response = chat_with_fallback(messages)
        raw = _clean_json(response)
        data = json.loads(raw)

        result = KnowledgeResult(
            relevant_docs=data.get("relevant_docs", []),
            answer_found=bool(data.get("answer_found", False)),
            answer_summary=data.get("answer_summary", ""),
            sources=data.get("sources", []),
            confidence=float(data.get("confidence", 0.0)),
        )

        elapsed = (time.perf_counter() - start) * 1000
        log.info(
            "knowledge_done",
            ticket_id=state.get("ticket_id"),
            answer_found=result.answer_found,
            sources=result.sources,
            latency_ms=round(elapsed),
        )

        return {
            **state,
            "knowledge_result": result.model_dump(),
            "agent_logs": state.get("agent_logs", [])
            + [
                {
                    "agent": "knowledge",
                    "answer_found": result.answer_found,
                    "sources": result.sources,
                    "doc_count": len(retrieved),
                    "latency_ms": round(elapsed),
                }
            ],
        }

    except Exception as exc:
        log.error("knowledge_failed", error=str(exc), ticket_id=state.get("ticket_id"))
        default = KnowledgeResult()
        return {
            **state,
            "knowledge_result": default.model_dump(),
            "agent_logs": state.get("agent_logs", [])
            + [{"agent": "knowledge", "error": str(exc)}],
        }


def _clean_json(raw: str) -> str:
    raw = raw.strip()
    if raw.startswith("```"):
        parts = raw.split("```")
        raw = parts[1] if len(parts) > 1 else raw
        if raw.startswith("json"):
            raw = raw[4:]
    return raw.strip()
