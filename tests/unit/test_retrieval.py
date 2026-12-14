from __future__ import annotations

from retrieval.bm25 import BM25, tokenize
from retrieval.chunking import chunk_document
from retrieval.search import rrf, search


def test_chunks_stay_inside_their_section():
    text = "Intro.\n\n## Refunds\n30 days.\n\n## Security\nUse 2FA."
    chunks = chunk_document("Guide", text)
    assert chunks == ["Guide\nIntro.", "Guide > Refunds\n30 days.", "Guide > Security\nUse 2FA."]


def test_long_paragraph_is_split_on_words():
    chunks = chunk_document("T", "word " * 500, max_chars=200)
    assert len(chunks) > 1
    assert all(len(c) <= 210 for c in chunks)


def test_tokenize_folds_plurals_and_drops_stopwords():
    assert tokenize("The refunds for my plans") == ["refund", "plan"]


def test_bm25_prefers_the_exact_term():
    scores = BM25(["error 429 rate limit", "password reset steps"]).scores("429 error")
    assert scores[0] > scores[1] == 0


def test_rrf_rewards_agreement_between_retrievers():
    assert rrf([["a", "b"], ["c", "b"]])[0][0] == "b"


def test_hybrid_finds_what_dense_order_misses(knowledge_base):
    assert search("429", k=1, mode="hybrid")[0].id == "limits_0"


def test_rerank_reorders_and_sets_relevance(knowledge_base, scripted_llm):
    scripted_llm["RankPassages"] = {"scores": [{"passage": 3, "score": 9}]}
    top = search("password", k=1, mode="hybrid_rerank")[0]
    assert top.relevance == 0.9


def test_rerank_failure_keeps_results_without_relevance(knowledge_base, monkeypatch):
    import agents.llm

    def boom(*args, **kwargs):
        raise RuntimeError("rate limit")

    monkeypatch.setattr(agents.llm, "structured", boom)
    results = search("password reset", mode="hybrid_rerank")
    assert results and all(c.relevance is None for c in results)
