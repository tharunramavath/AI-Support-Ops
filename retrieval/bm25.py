"""Okapi BM25 keyword scoring. Small enough to own instead of adding a dependency."""
from __future__ import annotations

import math
import re
from collections import Counter

_STOPWORDS = frozenset(
    "a an and are as at be but by can do for from have how i if in is it my of on or "
    "our that the their this to was we what when with you your".split()
)


def tokenize(text: str) -> list[str]:
    tokens = re.findall(r"[a-z0-9]+", text.lower())
    # Crude plural folding so "refunds" matches "refund".
    return [
        t[:-1] if len(t) > 3 and t.endswith("s") and not t.endswith("ss") else t
        for t in tokens
        if t not in _STOPWORDS
    ]


class BM25:
    def __init__(self, documents: list[str], k1: float = 1.5, b: float = 0.75):
        self.k1, self.b = k1, b
        self.term_counts = [Counter(tokenize(d)) for d in documents]
        self.lengths = [sum(c.values()) for c in self.term_counts]
        self.average_length = sum(self.lengths) / len(self.lengths) if documents else 0.0
        n = len(documents)
        frequency = Counter(term for counts in self.term_counts for term in counts)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in frequency.items()}

    def scores(self, query: str) -> list[float]:
        terms = tokenize(query)
        result = []
        for counts, length in zip(self.term_counts, self.lengths):
            norm = self.k1 * (1 - self.b + self.b * length / (self.average_length or 1))
            result.append(
                sum(
                    self.idf[t] * counts[t] * (self.k1 + 1) / (counts[t] + norm)
                    for t in terms
                    if t in counts
                )
            )
        return result
