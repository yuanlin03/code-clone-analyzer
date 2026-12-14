"""Deterministic token and conservative constant-aware method matching."""

from dataclasses import dataclass
from enum import Enum
from hashlib import sha256
from math import isfinite
from types import MappingProxyType
from typing import Mapping

from tree_sitter import Tree

from .binding import BindingLimits, extract_methods
from .ir import MethodIR, MethodId
from .models import Token
from .normalization import IdentifierMode, NormalizationConfig, normalize_tokens
from .resources import ResourceLimitError
from .semantic_analyzer import (
    PreparedSemanticMethod, SemanticLimits, compare_semantic_methods,
    prepare_semantic_method,
)
from .semantic_features import EvidenceStatus, SemanticComparison, SimilarityEvidence
from .similarity import cosine_similarity_counts, ngram_counts


class InventoryKind(str, Enum):
    SUPPORTED = "supported_scalar"
    UNSUPPORTED = "unsupported_concrete"
    RESOURCE_LIMITED = "resource_limited"
    BODYLESS = "bodyless"
    CONSTRUCTOR = "constructor"


class MethodMatchingMode(str, Enum):
    TOKEN_ONLY = "token_only"
    SEMANTIC_ASSISTED = "semantic_assisted"


class CandidateAdmission(str, Enum):
    TOKEN_THRESHOLD = "token_threshold"
    CONSTANT_AWARE_FALLBACK = "constant_aware_fallback"
    REJECTED = "rejected"


@dataclass(frozen=True, slots=True)
class MethodTokenFeatures:
    normalized_body_tokens: tuple[str, ...]
    ngram_vector: Mapping[tuple[str, ...], int]
    ngram_size: int
    status: EvidenceStatus
    reason: str | None = None


@dataclass(frozen=True, slots=True)
class MethodInventoryEntry:
    method: MethodIR
    kind: InventoryKind
    eligible_for_matching: bool
    token_features: MethodTokenFeatures | None
    semantic: PreparedSemanticMethod | None
    diagnostics: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class PreparedSemanticFile:
    source_fingerprint: str
    methods: tuple[MethodInventoryEntry, ...]
    status: EvidenceStatus
    diagnostics: tuple[str, ...] = ()

    @property
    def eligible_methods(self) -> tuple[MethodInventoryEntry, ...]:
        return tuple(item for item in self.methods if item.eligible_for_matching)


@dataclass(frozen=True, slots=True)
class CandidateMethodScore:
    method_a: MethodId
    method_b: MethodId
    score: float | None
    status: EvidenceStatus
    reason: str | None = None
    admission_reason: CandidateAdmission = CandidateAdmission.REJECTED
    fallback_eligible: bool | None = None
    fallback_evidence: float | None = None
    rejection_reason: str | None = None

    @property
    def token_score(self) -> float | None:
        return self.score


@dataclass(frozen=True, slots=True)
class SourceMethodCoverage:
    total_inventoried: int
    eligible_concrete: int
    supported_scalar: int
    unsupported_concrete: int
    resource_limited: int
    matched: int
    unmatched: int


@dataclass(frozen=True, slots=True)
class MetricAggregation:
    matched_mean: float | None
    evidence_coverage: float | None
    file_evidence_score: float | None
    available_pair_count: int
    eligible_method_denominator: int
    score_sum: float


@dataclass(frozen=True, slots=True)
class SelectedMethodPair:
    method_a: MethodId
    method_b: MethodId
    matching_score: float
    semantic_comparison: SemanticComparison
    admission_reason: CandidateAdmission = CandidateAdmission.TOKEN_THRESHOLD
    fallback_eligible: bool | None = None
    fallback_evidence: float | None = None


@dataclass(frozen=True, slots=True)
class SemanticFileComparison:
    status: EvidenceStatus
    candidate_scores: tuple[CandidateMethodScore, ...]
    selected_pairs: tuple[SelectedMethodPair, ...]
    unmatched_a: tuple[MethodId, ...]
    unmatched_b: tuple[MethodId, ...]
    coverage_a: float | None
    coverage_b: float | None
    symmetric_coverage: float | None
    source_a: SourceMethodCoverage
    source_b: SourceMethodCoverage
    metrics: Mapping[str, MetricAggregation]
    diagnostics: tuple[str, ...] = ()
    matching_mode: MethodMatchingMode = MethodMatchingMode.TOKEN_ONLY
    prepared_a: PreparedSemanticFile | None = None
    prepared_b: PreparedSemanticFile | None = None


_SEMANTIC_METRICS = (
    "cfg_node_similarity", "cfg_edge_similarity", "cfg_similarity",
    "def_use_similarity", "liveness_aware_def_use_similarity",
    "raw_expression_similarity", "constant_aware_expression_similarity",
)


def _method_kind(method: MethodIR) -> InventoryKind:
    if method.is_constructor:
        return InventoryKind.CONSTRUCTOR
    if method.body_span is None:
        return InventoryKind.BODYLESS
    if any(item.code == "resource_limit" for item in method.diagnostics):
        return InventoryKind.RESOURCE_LIMITED
    if method.status == "analyzable":
        return InventoryKind.SUPPORTED
    return InventoryKind.UNSUPPORTED


def _body_features(method: MethodIR, tokens: tuple[Token, ...], *, ngram_size: int,
                   normalization: NormalizationConfig) -> MethodTokenFeatures:
    assert method.body_span is not None
    body_tokens = tuple(token for token in tokens
                        if method.body_span.start_byte <= token.start_byte
                        and token.end_byte <= method.body_span.end_byte)
    normalized = tuple(normalize_tokens(list(body_tokens), normalization))
    counts = ngram_counts(normalized, ngram_size)
    if not counts:
        status = EvidenceStatus.UNAVAILABLE
        reason = ("empty method body" if not normalized else
                  f"body has fewer than {ngram_size} tokens for n-gram evidence")
    else:
        status, reason = EvidenceStatus.AVAILABLE, None
    return MethodTokenFeatures(normalized, MappingProxyType(dict(sorted(counts.items()))),
                               ngram_size, status, reason)


def prepare_semantic_file(
    tree: Tree,
    source: str,
    tokens: tuple[Token, ...],
    *,
    ngram_size: int = 3,
    binding_limits: BindingLimits | None = None,
    semantic_limits: SemanticLimits | None = None,
    matching_normalization: NormalizationConfig | None = None,
) -> PreparedSemanticFile:
    """Extract methods from the already-parsed tree and prepare each once."""
    normalization = matching_normalization or NormalizationConfig(IdentifierMode.GENERIC, False)
    fingerprint = sha256(source.encode("utf-8")).hexdigest()
    try:
        methods = extract_methods(tree, source, limits=binding_limits)
    except ResourceLimitError as error:
        return PreparedSemanticFile(fingerprint, (), EvidenceStatus.RESOURCE_LIMIT,
                                    (str(error),))
    inventory: list[MethodInventoryEntry] = []
    for method in methods:
        kind = _method_kind(method)
        eligible = method.body_span is not None and not method.is_constructor
        token_features = (_body_features(method, tokens, ngram_size=ngram_size,
                                         normalization=normalization)
                          if eligible else None)
        semantic = (prepare_semantic_method(method, limits=semantic_limits)
                    if eligible else None)
        if (kind is InventoryKind.SUPPORTED and semantic is not None
                and semantic.status is EvidenceStatus.RESOURCE_LIMIT):
            kind = InventoryKind.RESOURCE_LIMITED
        diagnostics = tuple(f"{item.code}: {item.message}" for item in method.diagnostics)
        if semantic is not None:
            diagnostics += semantic.diagnostics
            diagnostics += tuple(f"{family}: {message}"
                                 for family, messages in semantic.family_diagnostics
                                 for message in messages)
        inventory.append(MethodInventoryEntry(method, kind, eligible,
                                              token_features, semantic,
                                              tuple(dict.fromkeys(diagnostics))))
    return PreparedSemanticFile(fingerprint, tuple(inventory), EvidenceStatus.AVAILABLE)


def _method_identity_key(method_id: MethodId) -> tuple:
    return (method_id.index, method_id.signature)


def _matching_score(a: MethodTokenFeatures, b: MethodTokenFeatures) -> tuple[float | None, EvidenceStatus, str | None]:
    if not a.ngram_vector and not b.ngram_vector:
        return None, EvidenceStatus.UNAVAILABLE, "both methods have no n-gram evidence"
    if not a.ngram_vector or not b.ngram_vector:
        return 0.0, EvidenceStatus.AVAILABLE, "one method has no n-gram evidence"
    return cosine_similarity_counts(a.ngram_vector, b.ngram_vector), EvidenceStatus.AVAILABLE, None


def _coverage_record(prepared: PreparedSemanticFile, matched: set[MethodId],
                     unmatched: set[MethodId]) -> SourceMethodCoverage:
    entries = prepared.methods
    eligible = [item for item in entries if item.eligible_for_matching]
    return SourceMethodCoverage(
        len(entries), len(eligible),
        sum(item.kind is InventoryKind.SUPPORTED for item in entries),
        sum(item.kind is InventoryKind.UNSUPPORTED for item in entries),
        sum(item.kind is InventoryKind.RESOURCE_LIMITED for item in entries),
        len(matched), len(unmatched),
    )


def _metric_aggregation(scores: list[float], denominator: int) -> MetricAggregation:
    count = len(scores)
    total = sum(scores)
    if denominator == 0:
        coverage = None
    else:
        coverage = 2 * count / denominator
    if not count:
        return MetricAggregation(None, coverage, None, 0, denominator, 0.0)
    return MetricAggregation(total / count, coverage,
                             2 * total / denominator if denominator else None,
                             count, denominator, total)


def _return_feature_counts(entry: MethodInventoryEntry) -> dict:
    features = (entry.semantic.constant_aware_expression_features
                if entry.semantic is not None else None)
    if features is None:
        return {}
    return {key: value for key, value in features.counts.items()
            if isinstance(key, tuple) and len(key) == 2 and key[0] == "RETURN"}


def _safe_return_key(key) -> bool:
    """Accept only the normalized scalar grammar used by fallback evidence."""
    if not isinstance(key, tuple) or not key:
        return False
    tag = key[0]
    if tag in {"CONST_INT", "CONST_BOOLEAN"}:
        return len(key) == 3 and key[2] == ("int" if tag == "CONST_INT" else "boolean")
    if tag == "VARIABLE":
        return (len(key) == 3 and isinstance(key[2], tuple) and len(key[2]) == 3
                and key[2][0] == "PARAMETER")
    if tag == "PAREN":
        return len(key) == 3 and _safe_return_key(key[2])
    if tag == "UNARY":
        return len(key) == 4 and key[1] in {"+", "-", "!", "~"} and _safe_return_key(key[3])
    if tag == "BINARY":
        return (len(key) == 5 and key[1] in {
            "+", "-", "*", "/", "%", "==", "!=", "<", "<=", ">", ">=",
            "&&", "||", "&", "|", "^", "<<", ">>", ">>>",
        } and _safe_return_key(key[3]) and _safe_return_key(key[4]))
    return False


def _fallback_eligibility(a: MethodInventoryEntry, b: MethodInventoryEntry):
    """Return (eligible, reason, return evidence); deliberately conservative."""
    from .cfg import EdgeKind, NodeKind
    from .constant_propagation import EvaluationStatus

    for entry in (a, b):
        method = entry.method
        semantic = entry.semantic
        if entry.kind is not InventoryKind.SUPPORTED or method.body is None:
            return False, "both methods must have supported concrete scalar bodies", None
        if semantic is None or semantic.cfg is None or semantic.def_use is None:
            return False, "required prepared semantic artifacts are unavailable", None
        if semantic.constant_aware_status is not EvidenceStatus.AVAILABLE:
            return False, "constant-aware expression evidence is unavailable", None
        if semantic.constant_propagation is None or not semantic.constant_propagation.converged:
            return False, "converged constant-propagation evidence is unavailable", None
        if semantic.def_use.uses_without_definitions:
            return False, "reachable local read has no reaching definition", None
        if semantic.def_use.unavailable_use_ids:
            return False, "one or more variable-use facts are unavailable", None
        if any(use.reachable and not semantic.def_use.definitions_reaching_use.get(use.id)
               for use in semantic.def_use.uses):
            return False, "reachable local read has no reaching definition", None
        allowed_kinds = {NodeKind.ENTRY, NodeKind.EXIT, NodeKind.DECLARATION,
                         NodeKind.ASSIGNMENT, NodeKind.UPDATE, NodeKind.RETURN, NodeKind.EMPTY}
        active = set(semantic.cfg.reachable_node_ids)
        for node in semantic.cfg.nodes:
            if node.id not in active:
                continue
            if node.kind not in allowed_kinds:
                return False, "method has branching, looping, or unsupported control flow", None
            if node.kind is NodeKind.UNINITIALIZED_DECLARATION:
                return False, "method contains an uninitialized declaration", None
            if node.kind is NodeKind.ASSIGNMENT and getattr(node.statement, "operator", None) not in {"="}:
                return False, "method contains a non-simple assignment", None
            if node.kind is NodeKind.UPDATE and getattr(node.statement, "operator", None) not in {"++", "--"}:
                return False, "method contains an unsupported update", None
        if any(edge.kind in {EdgeKind.TRUE, EdgeKind.FALSE, EdgeKind.BACK,
                             EdgeKind.BREAK, EdgeKind.CONTINUE} for edge in semantic.cfg.edges
               if edge.source in active and edge.target in active):
            return False, "method has branching or looping control flow", None
        observations = semantic.constant_propagation.expression_observations
        # A scalar statement with no expression still has no hidden effect in this IR.
        for observation in observations:
            if observation.node_id in active and observation.evaluation.status is not EvaluationStatus.NORMAL:
                return False, (f"reachable expression evaluation is {observation.evaluation.status.value}"), None
        features = semantic.constant_aware_expression_features
        if features is None or not features.counts:
            return False, "constant-aware feature evidence is empty", None
        returns = _return_feature_counts(entry)
        if not returns:
            return False, "no return-value expression evidence", None
        if any(not _safe_return_key(key[1]) for key in returns):
            return False, "return expression contains a generic local or unsupported feature role", None
    types_a = {item.id: item.type_name for item in a.method.variables}
    types_b = {item.id: item.type_name for item in b.method.variables}
    params_a = tuple(types_a[var] for var in a.method.parameters)
    params_b = tuple(types_b[var] for var in b.method.parameters)
    if params_a != params_b:
        return False, "parameter type sequences are incompatible", None
    if a.method.return_type != b.method.return_type:
        return False, "return types are incompatible", None
    returns_a, returns_b = _return_feature_counts(a), _return_feature_counts(b)
    if returns_a != returns_b:
        return False, "constant-aware return-expression keys differ", None
    return True, "eligible: identical safe constant-aware return features", 1.0


def compare_semantic_files(
    prepared_a: PreparedSemanticFile,
    prepared_b: PreparedSemanticFile,
    *,
    matching_threshold: float = 0.50,
    max_candidate_method_pairs: int = 10_000,
    matching_mode: MethodMatchingMode = MethodMatchingMode.TOKEN_ONLY,
) -> SemanticFileComparison:
    """Greedy symmetric one-to-one matching, then independent aggregation."""
    if isinstance(matching_threshold, bool) or not isinstance(matching_threshold, (int, float)) or not isfinite(matching_threshold) or not 0 <= matching_threshold <= 1:
        raise ValueError("matching_threshold must be finite and in [0.0, 1.0]")
    if isinstance(max_candidate_method_pairs, bool) or not isinstance(max_candidate_method_pairs, int) or max_candidate_method_pairs <= 0:
        raise ValueError("max_candidate_method_pairs must be a positive integer")
    try:
        matching_mode = MethodMatchingMode(matching_mode)
    except (TypeError, ValueError) as error:
        raise ValueError("matching_mode must be TOKEN_ONLY or SEMANTIC_ASSISTED") from error
    eligible_a, eligible_b = prepared_a.eligible_methods, prepared_b.eligible_methods
    m, n = len(eligible_a), len(eligible_b)
    denominator = m + n
    empty_metrics = MappingProxyType({
        key: MetricAggregation(None, None, None, 0,
                               denominator, 0.0)
        for key in _SEMANTIC_METRICS
    })
    if prepared_a.status is not EvidenceStatus.AVAILABLE or prepared_b.status is not EvidenceStatus.AVAILABLE:
        status = (EvidenceStatus.RESOURCE_LIMIT if EvidenceStatus.RESOURCE_LIMIT in
                  (prepared_a.status, prepared_b.status) else EvidenceStatus.UNSUPPORTED)
        reason = prepared_a.diagnostics + prepared_b.diagnostics
        ca = _coverage_record(prepared_a, set(), set())
        cb = _coverage_record(prepared_b, set(), set())
        return SemanticFileComparison(status, (), (), (), (), None, None, None,
                                      ca, cb, empty_metrics, reason, matching_mode,
                                      prepared_a, prepared_b)
    if m * n > max_candidate_method_pairs:
        diagnostic = (f"candidate method-pair limit exceeded ({m} * {n} > "
                      f"{max_candidate_method_pairs})",)
        ca = _coverage_record(prepared_a, set(), set())
        cb = _coverage_record(prepared_b, set(), set())
        return SemanticFileComparison(EvidenceStatus.RESOURCE_LIMIT, (), (),
                                      (), (),
                                      None, None, None, ca, cb, empty_metrics,
                                      diagnostic, matching_mode, prepared_a, prepared_b)

    # Canonicalize the two source sides before tie sorting. Thus swapping API
    # arguments cannot change the undirected greedy matching.
    a_is_canonical = prepared_a.source_fingerprint <= prepared_b.source_fingerprint
    matrix: list[CandidateMethodScore] = []
    token_candidates: list[tuple[CandidateMethodScore, MethodInventoryEntry, MethodInventoryEntry]] = []
    fallback_candidates: list[tuple[CandidateMethodScore, MethodInventoryEntry, MethodInventoryEntry]] = []
    for left in eligible_a:
        assert left.token_features is not None
        for right in eligible_b:
            assert right.token_features is not None
            score, status, reason = _matching_score(left.token_features, right.token_features)
            token_admitted = score is not None and score > 0.0 and score >= matching_threshold
            item = CandidateMethodScore(
                left.method.id, right.method.id, score, status, reason,
                CandidateAdmission.TOKEN_THRESHOLD if token_admitted else CandidateAdmission.REJECTED,
                None, None, None if token_admitted else "token score did not meet the configured threshold",
            )
            if not token_admitted and matching_mode is MethodMatchingMode.SEMANTIC_ASSISTED:
                eligible, fallback_reason, evidence = _fallback_eligibility(left, right)
                item = CandidateMethodScore(
                    left.method.id, right.method.id, score, status, reason,
                    CandidateAdmission.CONSTANT_AWARE_FALLBACK if eligible else CandidateAdmission.REJECTED,
                    eligible, evidence,
                    None if eligible else fallback_reason,
                )
                if eligible:
                    fallback_candidates.append((item, left, right))
            matrix.append(item)
            if token_admitted:
                token_candidates.append((item, left, right))

    def candidate_key(candidate):
        item = candidate[0]
        first, second = ((_method_identity_key(item.method_a), _method_identity_key(item.method_b))
                         if a_is_canonical else
                         (_method_identity_key(item.method_b), _method_identity_key(item.method_a)))
        return (-item.score, first, second)

    token_candidates.sort(key=candidate_key)
    used_a: set[MethodId] = set()
    used_b: set[MethodId] = set()
    selected: list[SelectedMethodPair] = []
    metric_scores: dict[str, list[float]] = {key: [] for key in _SEMANTIC_METRICS}
    for item, left, right in token_candidates:
        if item.method_a in used_a or item.method_b in used_b:
            continue
        used_a.add(item.method_a)
        used_b.add(item.method_b)
        # Token matching admits unsupported concrete bodies. Their semantic
        # comparison remains unavailable per family and is retained as such.
        assert left.semantic is not None and right.semantic is not None
        semantic = compare_semantic_methods(left.semantic, right.semantic)
        selected.append(SelectedMethodPair(item.method_a, item.method_b,
                                           item.score, semantic,
                                           CandidateAdmission.TOKEN_THRESHOLD))
        for name in _SEMANTIC_METRICS:
            evidence: SimilarityEvidence | None = getattr(semantic, name)
            if evidence is not None and evidence.status is EvidenceStatus.AVAILABLE and evidence.score is not None:
                metric_scores[name].append(evidence.score)

    def fallback_key(candidate):
        item = candidate[0]
        first, second = ((_method_identity_key(item.method_a), _method_identity_key(item.method_b))
                         if a_is_canonical else
                         (_method_identity_key(item.method_b), _method_identity_key(item.method_a)))
        token_score = item.score if item.score is not None else -1.0
        return (-float(item.fallback_evidence or 0.0), -token_score, first, second)

    fallback_candidates.sort(key=fallback_key)
    matrix_index = {(item.method_a, item.method_b): index for index, item in enumerate(matrix)}
    for item, left, right in fallback_candidates:
        if item.method_a in used_a or item.method_b in used_b:
            continue
        used_a.add(item.method_a)
        used_b.add(item.method_b)
        assert left.semantic is not None and right.semantic is not None
        semantic = compare_semantic_methods(left.semantic, right.semantic)
        selected.append(SelectedMethodPair(item.method_a, item.method_b,
                                           item.score if item.score is not None else 0.0,
                                           semantic,
                                           CandidateAdmission.CONSTANT_AWARE_FALLBACK,
                                           item.fallback_eligible, item.fallback_evidence))
        for name in _SEMANTIC_METRICS:
            evidence = getattr(semantic, name)
            if evidence is not None and evidence.status is EvidenceStatus.AVAILABLE and evidence.score is not None:
                metric_scores[name].append(evidence.score)
        index = matrix_index[(item.method_a, item.method_b)]
        matrix[index] = CandidateMethodScore(
            item.method_a, item.method_b, item.score, item.status, item.reason,
            CandidateAdmission.CONSTANT_AWARE_FALLBACK, True,
            item.fallback_evidence, None,
        )

    unmatched_a = tuple(item.method.id for item in eligible_a if item.method.id not in used_a)
    unmatched_b = tuple(item.method.id for item in eligible_b if item.method.id not in used_b)
    coverage_a = len(selected) / m if m else None
    coverage_b = len(selected) / n if n else None
    symmetric = 2 * len(selected) / denominator if denominator else None
    metrics = MappingProxyType({name: _metric_aggregation(scores, denominator)
                                for name, scores in metric_scores.items()})
    ca = _coverage_record(prepared_a, used_a, set(unmatched_a))
    cb = _coverage_record(prepared_b, used_b, set(unmatched_b))
    diagnostics = tuple(dict.fromkeys(
        prepared_a.diagnostics + prepared_b.diagnostics
        + tuple(message for item in prepared_a.methods + prepared_b.methods
                for message in item.diagnostics)))
    return SemanticFileComparison(EvidenceStatus.AVAILABLE, tuple(matrix),
                                  tuple(selected), unmatched_a, unmatched_b,
                                  coverage_a, coverage_b, symmetric, ca, cb,
                                  metrics, diagnostics, matching_mode,
                                  prepared_a, prepared_b)
