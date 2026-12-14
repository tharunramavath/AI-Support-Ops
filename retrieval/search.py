"""
Hybrid retrieval.

  dense (embeddings) ─┐
                      ├─ reciprocal rank fusion ─> LLM reranker ─> top k
  BM25 (keywords) ────┘

Dense search handles paraphrases, BM25 handles exact terms such as error codes
and plan names. The reranker reads the query and each candidate together.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

import structlog
from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, Field

from agents import llm
from agents.prompts.system_prompts import RERANK_SYSTEM
from config.settings import get_settings
from retrieval.bm25 import BM25
from retrieval.store import get_collection

log = structlog.get_logger(__name__)

CANDIDATES_PER_RETRIEVER = 10
RERANK_CANDIDATES = 8
RRF_K = 60


@dataclass
class Chunk:
    id: str
    title: str
    content: str
    source: str
    score: float = 0.0  # meaning depends on the retrieval mode
    relevance: float | None = None  # reranker score in [0, 1], if reranked

    def as_dict(self) -> dict:
        return asdict(self)


class _Score(BaseModel):
    passage: int = Field(description="Passage number")
    score: int = Field(ge=0, le=10, description="0 = unrelated, 10 = fully answers the question")


class RankPassages(BaseModel):
    """Report how well each passage answers the question."""

    scores: list[_Score]


def rrf(rankings: list[list[str]], k: int = RRF_K) -> list[tuple[str, float]]:
    """Reciprocal rank fusion: combine ranked id lists without comparing raw scores."""
    fused: dict[str, float] = {}
    for ranking in rankings:
        for position, item in enumerate(ranking):
            fused[item] = fused.get(item, 0.0) + 1.0 / (k + position + 1)
    return sorted(fused.items(), key=lambda pair: pair[1], reverse=True)


def _corpus() -> dict[str, Chunk]:
    # Read on each query so every worker sees newly ingested documents. Fine for a
    # support knowledge base; a large corpus would need a persistent keyword index.
    data = get_collection().get(include=["documents", "metadatas"])
    return {
        i: Chunk(i, m.get("title", "Unknown"), d, m.get("source", "internal"))
        for i, d, m in zip(data["ids"], data["documents"], data["metadatas"])
    }


def _dense(query: str, n: int) -> list[str]:
    return get_collection().query(query_texts=[query], n_results=n, include=[])["ids"][0]


def _keyword(query: str, corpus: dict[str, Chunk], n: int) -> list[str]:
    ids = list(corpus)
    scores = BM25([corpus[i].content for i in ids]).scores(query)
    ranked = sorted(zip(ids, scores), key=lambda pair: pair[1], reverse=True)
    return [i for i, score in ranked[:n] if score > 0]


def rerank(query: str, chunks: list[Chunk]) -> list[Chunk]:
    """
    Order chunks by an LLM relevance score.

    On failure the fused order is kept and `relevance` stays None, which the
    decision step treats as "not confident enough to auto-reply".
    """
    passages = "\n\n".join(f"[{n}] {c.content[:600]}" for n, c in enumerate(chunks, 1))
    try:
        result = llm.structured(
            RankPassages,
            [
                SystemMessage(content=RERANK_SYSTEM),
                HumanMessage(content=f"Question:\n{query[:1500]}\n\nPassages:\n{passages}"),
            ],
        )
    except Exception as exc:
        log.warning("rerank_failed", error=str(exc)[:200])
        return chunks
    scored = {s.passage: s.score / 10 for s in result.scores}
    for n, chunk in enumerate(chunks, 1):
        chunk.relevance = scored.get(n, 0.0)
    return sorted(chunks, key=lambda c: c.relevance or 0.0, reverse=True)


def search(query: str, k: int = 4, mode: str | None = None) -> list[Chunk]:
    """`mode`: dense, bm25, hybrid or hybrid_rerank (default comes from settings)."""
    mode = mode or ("hybrid_rerank" if get_settings().rerank_enabled else "hybrid")
    corpus = _corpus()
    if not corpus or not query.strip():
        return []
    n = min(CANDIDATES_PER_RETRIEVER, len(corpus))

    rankings = []
    if mode != "bm25":
        rankings.append(_dense(query, n))
    if mode != "dense":
        rankings.append(_keyword(query, corpus, n))

    chunks = []
    for chunk_id, score in rrf(rankings):
        if chunk_id in corpus:
            chunk = corpus[chunk_id]
            chunk.score = round(score, 5)
            chunks.append(chunk)

    if mode == "hybrid_rerank":
        chunks = rerank(query, chunks[:RERANK_CANDIDATES])
    return chunks[:k]
