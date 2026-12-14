"""Unified bounded analysis that prepares each Java source only once."""

from collections import Counter
from dataclasses import dataclass, field

from .ast_analyzer import ast_feature_counts
from .binding import BindingLimits
from .clone_detector import (
    CloneMatch,
    _source_region,
    find_token_matches,
    interval_union_length,
)
from .models import Token
from .normalization import IdentifierMode, NormalizationConfig, normalize_tokens
from .parser import parse_java
from .resources import ResourceLimitError, ResourceLimits
from .similarity import cosine_similarity_counts, lcs_length, ngram_cosine_similarity
from .semantic_analyzer import SemanticLimits
from .semantic_file_analysis import (
    MethodMatchingMode, PreparedSemanticFile, SemanticFileComparison, compare_semantic_files,
    prepare_semantic_file,
)
from .tokenizer import tokenize_java


@dataclass(frozen=True, slots=True)
class AnalysisConfig:
    """Unified analysis policy and explicit computational resource limits."""

    normalization: NormalizationConfig = field(
        default_factory=lambda: NormalizationConfig(IdentifierMode.GENERIC, False)
    )
    ngram_size: int = 3
    min_clone_tokens: int = 15
    limits: ResourceLimits = field(default_factory=ResourceLimits)
    # Static analysis remains opt-in until the later CLI/UI integration phase.
    enable_static_analysis: bool = False
    method_matching_threshold: float = 0.50
    max_candidate_method_pairs: int = 10_000
    method_matching_normalization: NormalizationConfig = field(
        default_factory=lambda: NormalizationConfig(IdentifierMode.GENERIC, False)
    )
    binding_limits: BindingLimits = field(default_factory=BindingLimits)
    semantic_limits: SemanticLimits = field(default_factory=SemanticLimits)
    method_matching_mode: MethodMatchingMode = MethodMatchingMode.TOKEN_ONLY

    def __post_init__(self):
        if isinstance(self.ngram_size, bool) or not isinstance(self.ngram_size, int) or self.ngram_size <= 0:
            raise ValueError("ngram_size must be a positive integer")
        if isinstance(self.min_clone_tokens, bool) or not isinstance(self.min_clone_tokens, int) or self.min_clone_tokens <= 0:
            raise ValueError("min_clone_tokens must be a positive integer")
        if not isinstance(self.enable_static_analysis, bool):
            raise ValueError("enable_static_analysis must be a boolean")
        if (isinstance(self.method_matching_threshold, bool)
                or not isinstance(self.method_matching_threshold, (int, float))
                or not 0.0 <= self.method_matching_threshold <= 1.0):
            raise ValueError("method_matching_threshold must be in [0.0, 1.0]")
        if (isinstance(self.max_candidate_method_pairs, bool)
                or not isinstance(self.max_candidate_method_pairs, int)
                or self.max_candidate_method_pairs <= 0):
            raise ValueError("max_candidate_method_pairs must be a positive integer")
        if not isinstance(self.method_matching_normalization, NormalizationConfig):
            raise ValueError("method_matching_normalization must be a NormalizationConfig")
        try:
            object.__setattr__(self, "method_matching_mode", MethodMatchingMode(self.method_matching_mode))
        except (TypeError, ValueError) as error:
            raise ValueError("method_matching_mode must be TOKEN_ONLY or SEMANTIC_ASSISTED") from error


@dataclass(frozen=True, slots=True)
class PreparedJavaSource:
    """Immutable reusable parse, token, normalized, and AST feature data."""

    source: str
    tokens: tuple[Token, ...]
    normalized_tokens: tuple[str, ...]
    node_features: tuple[tuple[str, int], ...]
    edge_features: tuple[tuple[tuple[str, str, str], int], ...]
    config: AnalysisConfig
    static_analysis: PreparedSemanticFile | None = None

    @property
    def token_count(self) -> int:
        return len(self.tokens)


@dataclass(frozen=True, slots=True)
class PairAnalysisResult:
    """Independent token, AST-like, and local clone analysis outputs."""

    token_count_a: int
    token_count_b: int
    lcs_length: int
    lcs_similarity: float
    ngram_cosine_similarity: float
    ast_node_cosine_similarity: float
    ast_edge_cosine_similarity: float
    matches: tuple[CloneMatch, ...]
    covered_tokens_a: int
    covered_tokens_b: int
    coverage_a: float
    coverage_b: float
    static_analysis: SemanticFileComparison | None = None


def prepare_java_source(source: str, config: AnalysisConfig | None = None) -> PreparedJavaSource:
    """Parse, tokenize, normalize, and project one source exactly once."""
    if config is None:
        config = AnalysisConfig()
    encoded = source.encode("utf-8")
    if len(encoded) > config.limits.max_source_bytes:
        raise ResourceLimitError(
            f"source size {len(encoded)} bytes exceeds max_source_bytes ({config.limits.max_source_bytes})"
        )
    tree = parse_java(source)
    tokens = tokenize_java(source, tree=tree)
    if len(tokens) > config.limits.max_tokens:
        raise ResourceLimitError(f"token count {len(tokens)} exceeds max_tokens ({config.limits.max_tokens})")
    normalized = normalize_tokens(tokens, config.normalization)
    nodes, edges = ast_feature_counts(tree)
    static_result = None
    if config.enable_static_analysis:
        try:
            static_result = prepare_semantic_file(
                tree, source, tuple(tokens), ngram_size=config.ngram_size,
                binding_limits=config.binding_limits,
                semantic_limits=config.semantic_limits,
                matching_normalization=config.method_matching_normalization,
            )
        except Exception as error:
            # Keep legacy token/AST preparation available when the opt-in
            # analysis layer fails. The failure remains explicit to callers.
            from hashlib import sha256
            from .semantic_features import EvidenceStatus
            static_result = PreparedSemanticFile(
                sha256(source.encode("utf-8")).hexdigest(), (),
                EvidenceStatus.RESOURCE_LIMIT if isinstance(error, ResourceLimitError)
                else EvidenceStatus.UNSUPPORTED,
                (f"{type(error).__name__}: {error}",),
            )
    return PreparedJavaSource(
        source=source,
        tokens=tuple(tokens),
        normalized_tokens=tuple(normalized),
        node_features=tuple(nodes.items()),
        edge_features=tuple(edges.items()),
        config=config,
        static_analysis=static_result,
    )


def compare_prepared_sources(a: PreparedJavaSource, b: PreparedJavaSource) -> PairAnalysisResult:
    """Compare already-prepared sources without reparsing or retokenizing."""
    if a.config != b.config:
        raise ValueError("prepared sources must use the same AnalysisConfig")
    config = a.config
    cells = a.token_count * b.token_count
    # Both exact DP computations (LCS and local substring matching) count
    # against the pair budget; n-gram and feature cosine work is linear.
    total_dp_cells = 2 * cells
    if total_dp_cells > config.limits.max_dp_cells:
        raise ResourceLimitError(
            f"pair requires {total_dp_cells} DP cells, exceeding max_dp_cells ({config.limits.max_dp_cells})"
        )

    left, right = a.normalized_tokens, b.normalized_tokens
    common = lcs_length(left, right)
    if not left and not right:
        lcs_score = 1.0
    elif not left or not right:
        lcs_score = 0.0
    else:
        lcs_score = 2.0 * common / (len(left) + len(right))
    ngram_score = ngram_cosine_similarity(left, right, config.ngram_size)
    node_a, node_b = Counter(dict(a.node_features)), Counter(dict(b.node_features))
    edge_a, edge_b = Counter(dict(a.edge_features)), Counter(dict(b.edge_features))
    node_score = cosine_similarity_counts(node_a, node_b)
    edge_score = cosine_similarity_counts(edge_a, edge_b)
    token_matches = find_token_matches(
        left,
        right,
        config.min_clone_tokens,
        max_matches=config.limits.max_matches,
    )
    matches = tuple(
        CloneMatch(
            _source_region(a.tokens, match.start_a, match.end_a),
            _source_region(b.tokens, match.start_b, match.end_b),
            match.length,
        )
        for match in token_matches
    )
    covered_a = interval_union_length([(match.region_a.start_token, match.region_a.end_token) for match in matches])
    covered_b = interval_union_length([(match.region_b.start_token, match.region_b.end_token) for match in matches])
    static_result = None
    if config.enable_static_analysis:
        from .semantic_features import EvidenceStatus
        empty = PreparedSemanticFile("", (), EvidenceStatus.UNSUPPORTED,
                                     ("static-analysis artifacts were not prepared",))
        static_result = compare_semantic_files(
            a.static_analysis or empty, b.static_analysis or empty,
            matching_threshold=config.method_matching_threshold,
            max_candidate_method_pairs=config.max_candidate_method_pairs,
            matching_mode=config.method_matching_mode,
        )
    return PairAnalysisResult(
        token_count_a=a.token_count,
        token_count_b=b.token_count,
        lcs_length=common,
        lcs_similarity=lcs_score,
        ngram_cosine_similarity=ngram_score,
        ast_node_cosine_similarity=node_score,
        ast_edge_cosine_similarity=edge_score,
        matches=matches,
        covered_tokens_a=covered_a,
        covered_tokens_b=covered_b,
        coverage_a=covered_a / a.token_count if a.token_count else 0.0,
        coverage_b=covered_b / b.token_count if b.token_count else 0.0,
        static_analysis=static_result,
    )


def analyze_java_sources(
    source_a: str,
    source_b: str,
    config: AnalysisConfig | None = None,
) -> PairAnalysisResult:
    """Prepare and fully compare two raw Java source strings."""
    if config is None:
        config = AnalysisConfig()
    prepared_a = prepare_java_source(source_a, config)
    prepared_b = prepare_java_source(source_b, config)
    return compare_prepared_sources(prepared_a, prepared_b)
