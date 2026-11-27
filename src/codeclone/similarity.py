"""Exact token-sequence similarity algorithms using the standard library."""

from collections import Counter
from math import sqrt
from typing import Hashable, Mapping, Sequence


def cosine_similarity_counts(a: Mapping[Hashable, int], b: Mapping[Hashable, int]) -> float:
    """Cosine similarity for generic nonnegative integer feature counters."""
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    dot = sum(count * b.get(feature, 0) for feature, count in a.items())
    norm_a = sqrt(sum(count * count for count in a.values()))
    norm_b = sqrt(sum(count * count for count in b.values()))
    return min(1.0, max(0.0, dot / (norm_a * norm_b)))


def lcs_length(a: Sequence[str], b: Sequence[str]) -> int:
    """Return the exact longest common subsequence length.

    Dynamic programming takes O(len(a) * len(b)) time and O(min(len(a),
    len(b))) auxiliary space by keeping only the previous and current rows.
    """
    if len(a) < len(b):
        a, b = b, a
    previous = [0] * (len(b) + 1)
    for left in a:
        current = [0] * (len(b) + 1)
        for j, right in enumerate(b, 1):
            if left == right:
                current[j] = previous[j - 1] + 1
            else:
                current[j] = max(previous[j], current[j - 1])
        previous = current
    return previous[-1]


def lcs_similarity(a: Sequence[str], b: Sequence[str]) -> float:
    """Return ``2 * LCS(a, b) / (len(a) + len(b))`` (empty/empty is 1)."""
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    return 2.0 * lcs_length(a, b) / (len(a) + len(b))


def _validate_n(n: int) -> None:
    if n <= 0:
        raise ValueError("n must be a positive integer")


def ngram_counts(tokens: Sequence[str], n: int = 3) -> Counter[tuple[str, ...]]:
    """Count overlapping contiguous n-grams, keyed by token tuples."""
    _validate_n(n)
    return Counter(tuple(tokens[i:i + n]) for i in range(len(tokens) - n + 1))


def ngram_cosine_similarity(a: Sequence[str], b: Sequence[str], n: int = 3) -> float:
    """Cosine similarity of n-gram occurrence vectors.

    If both nonempty sequences are shorter than ``n``, no ordinary feature
    vectors exist: identical sequences score 1 and different sequences score
    0. This is a short-sequence fallback, not ordinary cosine similarity.
    """
    _validate_n(n)
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    counts_a = ngram_counts(a, n)
    counts_b = ngram_counts(b, n)
    if not counts_a and not counts_b:
        return 1.0 if a == b else 0.0
    return cosine_similarity_counts(counts_a, counts_b)
