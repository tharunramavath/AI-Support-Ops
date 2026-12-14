"""
LLM access with model fallback.

All LLM output is obtained through tool calling, so replies arrive as validated
arguments and never as JSON scraped out of free text.
"""
from __future__ import annotations

import time
from functools import lru_cache
from typing import TypeVar

import structlog
from langchain_core.messages import AIMessage
from pydantic import BaseModel

from config.settings import get_settings
from monitoring.tracer import record_llm_generation

log = structlog.get_logger(__name__)

Schema = TypeVar("Schema", bound=BaseModel)


def model_chain() -> list[tuple[str, str]]:
    """(provider, model) pairs to try, in order."""
    s = get_settings()
    models = {
        "groq": [s.groq_model, s.groq_fallback_model],
        "gemini": [s.gemini_model],
    }
    keys = {"groq": s.groq_api_key, "gemini": s.gemini_api_key}
    chain: list[tuple[str, str]] = []
    for provider in (s.llm_provider, s.llm_fallback_provider):
        for model in models[provider]:
            if keys[provider] and model and (provider, model) not in chain:
                chain.append((provider, model))
    return chain


@lru_cache(maxsize=8)
def _client(provider: str, model: str):
    s = get_settings()
    # No client-side retries: waiting out a rate limit costs more time than
    # moving straight to the next model in the chain.
    if provider == "groq":
        from langchain_groq import ChatGroq

        options = {"reasoning_effort": "low"} if "gpt-oss" in model else {}
        return ChatGroq(
            model=model, api_key=s.groq_api_key, temperature=0, max_retries=0,
            timeout=20, **options,
        )
    from langchain_google_genai import ChatGoogleGenerativeAI

    return ChatGoogleGenerativeAI(
        model=model, google_api_key=s.gemini_api_key, temperature=0, max_retries=0, timeout=20
    )


def call_tools(messages: list, tools: list, tool_choice: str = "required", validate=None):
    """
    Ask the model to call one of `tools`; return the AIMessage.

    A model that errors, returns no tool call, or fails `validate` is skipped.
    """
    last_error: Exception | str = "no LLM API key configured"
    for provider, model in model_chain():
        start = time.perf_counter()
        try:
            client = _client(provider, model).bind_tools(tools, tool_choice=tool_choice)
            response: AIMessage = client.invoke(messages)
            if not response.tool_calls:
                raise ValueError("model returned no tool call")
            if validate:
                validate(response)
        except Exception as exc:
            last_error = exc
            log.warning("llm_call_failed", provider=provider, model=model, error=str(exc)[:200])
            continue

        usage = response.usage_metadata or {}
        log.info(
            "llm_call_ok",
            model=model,
            latency_ms=round((time.perf_counter() - start) * 1000),
            tokens=usage.get("total_tokens"),
        )
        record_llm_generation(
            model=model,
            provider=provider,
            messages=messages,
            output=str(response.tool_calls),
            usage={
                "input": usage.get("input_tokens", 0),
                "output": usage.get("output_tokens", 0),
                "total": usage.get("total_tokens", 0),
            },
        )
        return response
    raise RuntimeError(f"All LLM models failed. Last error: {last_error}")


def structured(schema: type[Schema], messages: list) -> Schema:
    """Return the model's answer as a validated `schema` instance."""

    def validate(response: AIMessage) -> None:
        schema.model_validate(response.tool_calls[0]["args"])

    response = call_tools(messages, [schema], validate=validate)
    return schema.model_validate(response.tool_calls[0]["args"])
