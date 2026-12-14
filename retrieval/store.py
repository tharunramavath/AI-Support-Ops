"""ChromaDB collection: document ingestion and deletion."""
from __future__ import annotations

import hashlib
import os
from functools import lru_cache

import structlog

from config.settings import get_settings
from retrieval.chunking import chunk_document

log = structlog.get_logger(__name__)


@lru_cache(maxsize=1)
def get_collection():
    """
    The knowledge base collection.

    Uses the ChromaDB server, and falls back to an on-disk in-process client
    when the server is not running.
    """
    import chromadb
    from chromadb.utils.embedding_functions import SentenceTransformerEmbeddingFunction

    settings = get_settings()
    embedder = SentenceTransformerEmbeddingFunction(
        model_name=settings.embedding_model, device=settings.embedding_device
    )
    try:
        client = chromadb.HttpClient(host=settings.chroma_host, port=settings.chroma_port)
        client.heartbeat()
        log.info("chromadb_http_connected", host=settings.chroma_host)
    except Exception:
        log.warning("chromadb_http_unavailable_using_persistent")
        os.makedirs("./data/chroma", exist_ok=True)
        client = chromadb.PersistentClient(path="./data/chroma")

    return client.get_or_create_collection(
        name=settings.chroma_collection,
        embedding_function=embedder,
        metadata={"hnsw:space": "cosine"},
    )


def ingest_document(
    title: str,
    content: str,
    source: str = "manual",
    tags: list[str] | None = None,
) -> str:
    """Chunk, embed and store a document. Re-ingesting a title replaces it."""
    chunks = chunk_document(title, content)
    if not chunks:
        return ""
    collection = get_collection()
    delete_document(title)
    doc_id = hashlib.sha256(title.encode()).hexdigest()[:16]
    ids = [f"{doc_id}_{i}" for i in range(len(chunks))]
    collection.upsert(
        ids=ids,
        documents=chunks,
        metadatas=[
            {"title": title, "source": source, "tags": ",".join(tags or []), "chunk_index": i}
            for i in range(len(chunks))
        ],
    )
    log.info("document_ingested", title=title, chunks=len(chunks))
    return ids[0]


def delete_document(title: str, doc_id: str = "") -> None:
    """Remove every chunk of a document."""
    try:
        collection = get_collection()
        ids = (collection.get(where={"title": title}, include=[]) or {}).get("ids", [])
        if ids:
            collection.delete(ids=ids)
            log.info("document_deleted_from_vectors", title=title, chunks=len(ids))
    except Exception as exc:
        log.warning("vector_delete_failed", title=title, doc_id=doc_id, error=str(exc))
