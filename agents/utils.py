"""
Shared utility functions for agents, including LLM output cleaning and parsing.
"""
from __future__ import annotations

import json
from typing import Any


def clean_json_string(raw: str) -> str:
    """
    Strips markdown code blocks, prefixes, or suffixes from a string
    so that it contains only the raw JSON.
    """
    raw = raw.strip()
    # Handle wrapping in markdown code blocks
    if "```" in raw:
        # Split by ``` and locate the block containing the json
        parts = raw.split("```")
        for part in parts:
            part_str = part.strip()
            if part_str.startswith("{") or part_str.startswith("["):
                raw = part_str
                break
            elif part_str.startswith("json"):
                raw = part_str[4:].strip()
                break
    return raw.strip()


def clean_and_parse_json(raw: str) -> dict[str, Any]:
    """
    Cleans a raw string of markdown and parses it into a dictionary.
    """
    cleaned = clean_json_string(raw)
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        # Fallback: attempt to find the first '{' and last '}'
        start_idx = cleaned.find("{")
        end_idx = cleaned.rfind("}")
        if start_idx != -1 and end_idx != -1 and end_idx > start_idx:
            try:
                return json.loads(cleaned[start_idx : end_idx + 1])
            except json.JSONDecodeError:
                pass
        raise


def to_bool(value: Any) -> bool:
    """
    Safely converts variable types (e.g. string 'true'/'false' from LLMs) to a boolean.
    """
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        return value.strip().lower() in ("true", "1", "yes", "on")
    return False
