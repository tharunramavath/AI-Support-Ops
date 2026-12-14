"""Heading-aware chunking: each chunk stays inside one section of a document."""
from __future__ import annotations

import re

MAX_CHARS = 700


def chunk_document(title: str, content: str, max_chars: int = MAX_CHARS) -> list[str]:
    """
    Split a document on headings, then pack paragraphs up to `max_chars`.

    Every chunk starts with "title > heading" so that it still makes sense, and
    stays searchable, when retrieved on its own.
    """
    chunks: list[str] = []
    heading = ""
    buffer: list[str] = []

    def flush() -> None:
        body = "\n\n".join(buffer).strip()
        if body:
            prefix = f"{title} > {heading}" if heading else title
            chunks.append(f"{prefix}\n{body}")
        buffer.clear()

    for block in re.split(r"\n\s*\n|\n(?=#)", content.strip()):
        block = block.strip()
        if not block:
            continue
        if block.startswith("#"):
            flush()
            first, _, block = block.partition("\n")
            heading = first.lstrip("# ").strip()
            block = block.strip()
            if not block:
                continue
        if buffer and sum(map(len, buffer)) + len(block) > max_chars:
            flush()
        # A single oversized paragraph is cut on word boundaries.
        while len(block) > max_chars:
            cut = block.rfind(" ", 0, max_chars)
            cut = cut if cut > 0 else max_chars
            buffer.append(block[:cut])
            flush()
            block = block[cut:].strip()
        if block:
            buffer.append(block)
    flush()
    return chunks
