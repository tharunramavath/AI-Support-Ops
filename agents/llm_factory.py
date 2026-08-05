"""
LLM factory with automatic fallback between providers (Gemini ↔ Groq).

All agents import `get_llm()` / `chat_with_fallback()` — they never construct
LLM clients directly. This keeps provider configuration in one place and
ensures every agent gets the same retry + fallback behaviour.

Design notes:
  * Instances are cached by (provider, model) so we don't rebuild clients per
    call (client construction can be expensive / hit provider limits).
  * `chat_with_fallback(messages)` tries the primary provider first; on
    rate-limit / auth / network errors it transparently retries with the
    configured fallback provider.
  * Because LangGraph nodes run in worker threads, everything here is
    synchronous — no asyncio event-loop gymnastics.
"""
from __future__ import annotations

import time
from typing import Optional

import structlog
from langchain_core.language_models import BaseChatModel
from tenacity import (
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from config.settings import get_settings

log = structlog.get_logger(__name__)

_llm_cache: dict[str, BaseChatModel] = {}


def _build_gemini(model: Optional[str] = None) -> BaseChatModel:
    """Construct a Gemini (Google Generative AI) chat model."""
    from langchain_google_genai import ChatGoogleGenerativeAI

    s = get_settings()
    return ChatGoogleGenerativeAI(
        model=model or s.gemini_model,
        google_api_key=s.gemini_api_key,
        temperature=0.1,
        max_retries=2,
        timeout=30,
    )


def _build_groq(model: Optional[str] = None) -> BaseChatModel:
    """Construct a Groq (Llama) chat model."""
    from langchain_groq import ChatGroq

    s = get_settings()
    return ChatGroq(
        model=model or s.groq_model,
        groq_api_key=s.groq_api_key,
        temperature=0.1,
        max_retries=2,
        request_timeout=30,
    )


def get_llm(provider: Optional[str] = None, model: Optional[str] = None) -> BaseChatModel:
    """
    Return a cached LLM instance for the given provider (default: configured).

    Args:
        provider: "gemini" or "groq". Defaults to `LLM_PROVIDER`.
        model:    optional model override. Defaults to the provider's configured model.
    """
    s = get_settings()
    provider = provider or s.llm_provider
    cache_key = f"{provider}:{model or 'default'}"

    if cache_key not in _llm_cache:
        if provider == "gemini":
            _llm_cache[cache_key] = _build_gemini(model)
        elif provider == "groq":
            _llm_cache[cache_key] = _build_groq(model)
        else:
            raise ValueError(f"Unknown provider: {provider}")
        log.info("llm_initialised", provider=provider, model=model or "default")

    return _llm_cache[cache_key]


@retry(
    retry=retry_if_exception_type(Exception),
    stop=stop_after_attempt(2),
    wait=wait_exponential(multiplier=1, min=1, max=5),
    reraise=True,
)
def _invoke_once(llm: BaseChatModel, messages) -> str:
    """Invoke a chat model once with bounded retries. Returns content as str."""
    result = llm.invoke(messages)
    return result.content


def chat_with_fallback(messages) -> str:
    """
    Send messages to the primary LLM; transparently fall back on failure.

    Tries providers in order: [primary, fallback]. If the primary raises a
    transient error (rate limit, timeout, 5xx) it retries briefly, then tries
    the fallback provider, then finally raises so the caller's agent-level
    error handling kicks in.

    Returns:
        The model response content as a string.

    Raises:
        RuntimeError: if every configured provider fails.
    """
    s = get_settings()
    providers = [s.llm_provider]
    if s.llm_fallback_provider != s.llm_provider:
        providers.append(s.llm_fallback_provider)

    last_exc: Optional[Exception] = None
    for provider in providers:
        try:
            start = time.perf_counter()
            llm = get_llm(provider=provider)
            content = _invoke_once(llm, messages)
            elapsed = (time.perf_counter() - start) * 1000
            log.info(
                "llm_invocation_ok",
                provider=provider,
                latency_ms=round(elapsed),
            )
            return content
        except Exception as exc:
            last_exc = exc
            log.warning(
                "llm_invocation_failed",
                provider=provider,
                error=str(exc)[:200],
            )

    raise RuntimeError(f"All LLM providers failed. Last error: {last_exc}") from last_exc
