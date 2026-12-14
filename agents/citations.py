"""Check that a drafted reply is backed by the passages it cites. No LLM involved."""
from __future__ import annotations

import re


def _normalise(text: str) -> str:
    text = text.lower().replace("’", "'").replace("–", "-").replace("—", "-")
    return " ".join(re.sub(r"[*_`#>\"]|(?<=\s)-(?=\s)", " ", f" {text} ").split()).strip(" .")


def _numbers(text: str) -> set[str]:
    text = re.sub(r"(?m)^\s*\d+[.)]\s", "", text)  # list markers are not claims
    return {n.replace(",", "") for n in re.findall(r"\d+(?:,\d{3})*(?:\.\d+)?", text)}


def verify(
    reply: str, citations: list[dict], passages: list[dict], other_sources: list[str]
) -> list[str]:
    """
    Return the problems found (empty list = verified).

    1. Each citation names a retrieved passage and quotes it verbatim.
    2. Each number in the reply appears in a cited passage, the customer's
       messages or a tool result.
    """
    by_id = {p["id"]: p["content"] for p in passages}
    problems = []
    cited = []

    if not citations:
        problems.append("reply has no citations")
    for c in citations:
        source = by_id.get(c.get("passage_id"))
        quote = _normalise(c.get("quote", ""))
        if source is None:
            problems.append(f"cites unknown passage '{c.get('passage_id')}'")
        elif len(quote) < 12 or quote not in _normalise(source):
            problems.append(f"quote not found in passage '{c.get('passage_id')}'")
        else:
            cited.append(source)

    supported = _numbers("\n".join(cited + other_sources))
    unsupported = sorted(_numbers(reply) - supported)
    if unsupported:
        problems.append(f"unsupported numbers: {', '.join(unsupported)}")
    return problems
