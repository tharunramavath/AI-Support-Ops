"""
File Ingestion Router
Upload PDFs, Word docs, or text files to the knowledge base.
"""
from __future__ import annotations

import asyncio
import io
import structlog
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from agents.knowledge_agent import ingest_document
from db.database import KnowledgeDocument, get_db

log = structlog.get_logger(__name__)
router = APIRouter()

ALLOWED_TYPES = {
    "application/pdf",
    "text/plain",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "text/markdown",
    "text/html",
}

# Hard cap on uploaded file size (10 MB) to protect the ingestion pipeline
# from resource exhaustion.
MAX_FILE_BYTES = 10 * 1024 * 1024


@router.post("/file", status_code=201)
async def ingest_file(
    file: UploadFile = File(...),
    title: str = Form(...),
    source: str = Form("upload"),
    tags: str = Form(""),
    db: AsyncSession = Depends(get_db),
):
    """
    Upload a PDF, DOCX, or text file and ingest it into the knowledge base.
    """
    content_type = file.content_type or "text/plain"
    if content_type not in ALLOWED_TYPES:
        raise HTTPException(
            415,
            detail=f"Unsupported file type: {content_type}. "
                   f"Allowed: {', '.join(ALLOWED_TYPES)}",
        )

    raw = await file.read()
    if len(raw) > MAX_FILE_BYTES:
        raise HTTPException(
            413,
            detail=f"File too large. Maximum allowed is {MAX_FILE_BYTES // (1024 * 1024)} MB",
        )

    # PDF/docx text extraction is CPU-bound — run off the event loop.
    text = await asyncio.to_thread(
        _extract_text, raw, content_type, file.filename or ""
    )

    if not text.strip():
        raise HTTPException(400, detail="Could not extract text from the uploaded file")

    tag_list = [t.strip() for t in tags.split(",") if t.strip()]

    doc_id = await asyncio.to_thread(
        ingest_document,
        title=title,
        content=text,
        source=source,
        tags=tag_list,
    )

    doc = KnowledgeDocument(
        title=title,
        content=text[:5000],  # Store preview
        source=source,
        tags=tag_list,
        chroma_doc_id=doc_id,
    )
    db.add(doc)
    await db.commit()

    log.info("file_ingested", title=title, size=len(raw), source=source)
    return {
        "status": "ingested",
        "title": title,
        "chars": len(text),
        "doc_id": doc_id,
    }


def _extract_text(raw: bytes, content_type: str, filename: str) -> str:
    """Extract plain text from various file formats."""
    try:
        if content_type == "application/pdf":
            import pypdf
            reader = pypdf.PdfReader(io.BytesIO(raw))
            return "\n\n".join(
                page.extract_text() or "" for page in reader.pages
            )

        if content_type == "application/vnd.openxmlformats-officedocument.wordprocessingml.document":
            import docx
            doc = docx.Document(io.BytesIO(raw))
            return "\n\n".join(para.text for para in doc.paragraphs if para.text)

        # Plain text, markdown, HTML
        return raw.decode("utf-8", errors="replace")

    except Exception as exc:
        log.warning("text_extraction_failed", filename=filename, error=str(exc))
        # Last-resort: decode as UTF-8
        return raw.decode("utf-8", errors="replace")
