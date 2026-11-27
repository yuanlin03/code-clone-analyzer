"""Pairwise Java source token analysis."""

from dataclasses import dataclass

from .normalization import NormalizationConfig, normalize_tokens
from .similarity import lcs_length, lcs_similarity, ngram_cosine_similarity
from .tokenizer import tokenize_java


@dataclass(frozen=True, slots=True)
class TokenSimilarityResult:
    """Independent pairwise similarity measurements over normalized tokens."""

    token_count_a: int
    token_count_b: int
    lcs_length: int
    lcs_similarity: float
    ngram_cosine_similarity: float
    ngram_size: int


def compare_java_sources(
    source_a: str,
    source_b: str,
    config: NormalizationConfig,
    ngram_size: int = 3,
) -> TokenSimilarityResult:
    """Tokenize each Java source once and compare its normalized token stream."""
    # Validate before parsing, including for empty input sequences.
    if ngram_size <= 0:
        raise ValueError("ngram_size must be a positive integer")
    tokens_a = tokenize_java(source_a)
    tokens_b = tokenize_java(source_b)
    normalized_a = normalize_tokens(tokens_a, config)
    normalized_b = normalize_tokens(tokens_b, config)
    common = lcs_length(normalized_a, normalized_b)
    if not normalized_a and not normalized_b:
        lcs_score = 1.0
    elif not normalized_a or not normalized_b:
        lcs_score = 0.0
    else:
        lcs_score = 2.0 * common / (len(normalized_a) + len(normalized_b))
    return TokenSimilarityResult(
        token_count_a=len(normalized_a),
        token_count_b=len(normalized_b),
        lcs_length=common,
        lcs_similarity=lcs_score,
        ngram_cosine_similarity=ngram_cosine_similarity(normalized_a, normalized_b, ngram_size),
        ngram_size=ngram_size,
    )
