"""Exact local clone detection over normalized contiguous token sequences."""

from dataclasses import dataclass
from typing import Sequence

from .models import Token
from .normalization import IdentifierMode, NormalizationConfig, normalize_tokens
from .tokenizer import tokenize_java
from .resources import ResourceLimitError


@dataclass(frozen=True, slots=True)
class TokenMatch:
    """A maximal match with zero-based, half-open token index ranges."""

    start_a: int
    end_a: int
    start_b: int
    end_b: int

    @property
    def length(self) -> int:
        """Number of matched tokens in either range."""
        return self.end_a - self.start_a


@dataclass(frozen=True, slots=True)
class SourceRegion:
    """A source span with half-open token/UTF-8 byte ranges and exclusive end."""

    start_token: int
    end_token: int
    start_byte: int
    end_byte: int
    start_line: int
    end_line: int
    start_column: int
    end_column: int


@dataclass(frozen=True, slots=True)
class CloneMatch:
    """A pair of original source regions and their exact matched token count."""

    region_a: SourceRegion
    region_b: SourceRegion
    matched_tokens: int


@dataclass(frozen=True, slots=True)
class CloneDetectionResult:
    """All pairwise maximal matches and their union token coverage."""

    token_count_a: int
    token_count_b: int
    matches: tuple[CloneMatch, ...]
    covered_tokens_a: int
    covered_tokens_b: int
    coverage_a: float
    coverage_b: float
    min_tokens: int


def _validate_min_tokens(min_tokens: int) -> None:
    if isinstance(min_tokens, bool) or not isinstance(min_tokens, int) or min_tokens <= 0:
        raise ValueError("min_tokens must be a positive integer")


def find_token_matches(
    a: Sequence[str],
    b: Sequence[str],
    min_tokens: int = 15,
    *,
    max_matches: int | None = None,
) -> list[TokenMatch]:
    """Find every maximal exact contiguous token match of at least ``min_tokens``.

    Uses longest-common-substring dynamic programming in O(m*n) time and
    O(min(m, n)) rolling-row memory, excluding output storage. Repetitive
    sequences can yield a large number of distinct maximal occurrence pairs.
    """
    _validate_min_tokens(min_tokens)
    if max_matches is not None and (isinstance(max_matches, bool) or not isinstance(max_matches, int) or max_matches <= 0):
        raise ValueError("max_matches must be a positive integer or None")
    m, n = len(a), len(b)
    if not m or not n or m < min_tokens or n < min_tokens:
        return []

    # Keep columns on the shorter sequence for O(min(m,n)) memory.
    swapped = n > m
    rows, cols = (b, a) if swapped else (a, b)
    previous = [0] * (len(cols) + 1)
    maximal: list[TokenMatch] = []
    for i, row_token in enumerate(rows):
        current = [0] * (len(cols) + 1)
        for j, col_token in enumerate(cols, 1):
            if row_token == col_token:
                length = previous[j - 1] + 1
                current[j] = length
                if length >= min_tokens:
                    start_rows = i - length + 1
                    start_cols = j - length
                    start_a, start_b = ((start_cols, start_rows) if swapped else (start_rows, start_cols))
                    end_a, end_b = start_a + length, start_b + length
                    extends_left = start_a > 0 and start_b > 0 and a[start_a - 1] == b[start_b - 1]
                    extends_right = end_a < m and end_b < n and a[end_a] == b[end_b]
                    if not extends_left and not extends_right:
                        if max_matches is not None and len(maximal) >= max_matches:
                            raise ResourceLimitError(f"max_matches limit exceeded ({max_matches})")
                        maximal.append(TokenMatch(start_a, end_a, start_b, end_b))
        previous = current

    # Each maximal diagonal run is emitted only at its final equal-token cell;
    # earlier cells are rejected by the right-extension check above.
    maximal.sort(key=lambda match: (-match.length, match.start_a, match.start_b))
    return maximal


def interval_union_length(intervals: Sequence[tuple[int, int]]) -> int:
    """Return the union length of zero-based half-open intervals."""
    if not intervals:
        return 0
    ordered = sorted(intervals)
    total = 0
    start, end = ordered[0]
    for next_start, next_end in ordered[1:]:
        if next_start <= end:
            end = max(end, next_end)
        else:
            total += end - start
            start, end = next_start, next_end
    return total + end - start


def _source_region(tokens: Sequence[Token], start: int, end: int) -> SourceRegion:
    first, last = tokens[start], tokens[end - 1]
    return SourceRegion(
        start_token=start,
        end_token=end,
        start_byte=first.start_byte,
        end_byte=last.end_byte,
        start_line=first.start_line,
        end_line=last.end_line,
        start_column=first.start_column,
        end_column=last.end_column,
    )


def extract_source_fragment(source: str, region: SourceRegion) -> str:
    """Extract the exact original region using its half-open UTF-8 byte span.

    Whitespace and comments between the first and last matched tokens are
    preserved because slicing uses original source bytes, not normalized text.
    """
    return source.encode("utf-8")[region.start_byte:region.end_byte].decode("utf-8")


def detect_java_clones(
    source_a: str,
    source_b: str,
    config: NormalizationConfig | None = None,
    min_tokens: int = 15,
) -> CloneDetectionResult:
    """Detect exact maximal local matches in independently normalized sources.

    GENERIC identifiers with literal normalization disabled is the default.
    CONSISTENT normalization is file-wide and identifiers before a region can
    alter placeholder numbers; it is not invariant to arbitrary insertions.
    GENERIC mode can raise false-positive matches. Neither mode resolves scope.
    """
    _validate_min_tokens(min_tokens)
    if config is None:
        config = NormalizationConfig(identifier_mode=IdentifierMode.GENERIC)
    tokens_a = tokenize_java(source_a)
    tokens_b = tokenize_java(source_b)
    normalized_a = normalize_tokens(tokens_a, config)
    normalized_b = normalize_tokens(tokens_b, config)
    token_matches = find_token_matches(normalized_a, normalized_b, min_tokens)
    matches = tuple(
        CloneMatch(
            region_a=_source_region(tokens_a, match.start_a, match.end_a),
            region_b=_source_region(tokens_b, match.start_b, match.end_b),
            matched_tokens=match.length,
        )
        for match in token_matches
    )
    covered_a = interval_union_length([(m.region_a.start_token, m.region_a.end_token) for m in matches])
    covered_b = interval_union_length([(m.region_b.start_token, m.region_b.end_token) for m in matches])
    return CloneDetectionResult(
        token_count_a=len(tokens_a),
        token_count_b=len(tokens_b),
        matches=matches,
        covered_tokens_a=covered_a,
        covered_tokens_b=covered_b,
        coverage_a=covered_a / len(tokens_a) if tokens_a else 0.0,
        coverage_b=covered_b / len(tokens_b) if tokens_b else 0.0,
        min_tokens=min_tokens,
    )
