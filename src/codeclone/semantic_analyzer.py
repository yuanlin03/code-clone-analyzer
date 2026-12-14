"""Reusable preparation and comparison pipeline for semantic method features."""

from dataclasses import dataclass, replace
from types import MappingProxyType

from .cfg import CFGConstructionError, CFGLimits, ControlFlowGraph, build_cfg
from .def_use import DefUseLimits, DefUseResult, build_def_use_chains
from .ir import MethodIR, MethodId
from .liveness import LivenessLimits, LivenessResult, analyze_liveness
from .constant_propagation import (
    ConstantPropagationLimits, ConstantPropagationResult,
    analyze_constant_propagation,
)
from .reaching_definitions import (
    ReachingDefinitionsLimits, ReachingDefinitionsResult,
    analyze_reaching_definitions,
)
from .resources import ResourceLimitError
from .similarity import cosine_similarity_counts
from .semantic_features import (
    CFGFeatures, DefUseFeatures, EvidenceStatus, ExpressionFeatures,
    LivenessAwareDefUseFeatures, SemanticComparison, SimilarityEvidence,
    compare_feature_sets, extract_cfg_features, extract_constant_aware_features,
    extract_def_use_features, extract_liveness_aware_features,
    extract_raw_expression_features,
)


@dataclass(frozen=True, slots=True)
class SemanticLimits:
    cfg: CFGLimits = CFGLimits()
    reaching_definitions: ReachingDefinitionsLimits = ReachingDefinitionsLimits()
    def_use: DefUseLimits = DefUseLimits()
    liveness: LivenessLimits = LivenessLimits()
    constant_propagation: ConstantPropagationLimits = ConstantPropagationLimits()


@dataclass(frozen=True, slots=True)
class PreparedSemanticMethod:
    method_id: MethodId
    method_ir: MethodIR
    status: EvidenceStatus
    cfg: ControlFlowGraph | None
    reaching_definitions: ReachingDefinitionsResult | None
    def_use: DefUseResult | None
    cfg_features: CFGFeatures | None
    def_use_features: DefUseFeatures | None
    diagnostics: tuple[str, ...]
    liveness: LivenessResult | None = None
    liveness_status: EvidenceStatus = EvidenceStatus.UNAVAILABLE
    liveness_aware_features: LivenessAwareDefUseFeatures | None = None
    liveness_aware_status: EvidenceStatus = EvidenceStatus.UNAVAILABLE
    constant_propagation: ConstantPropagationResult | None = None
    constant_propagation_status: EvidenceStatus = EvidenceStatus.UNAVAILABLE
    raw_expression_features: ExpressionFeatures | None = None
    raw_expression_status: EvidenceStatus = EvidenceStatus.UNAVAILABLE
    constant_aware_expression_features: ExpressionFeatures | None = None
    constant_aware_status: EvidenceStatus = EvidenceStatus.UNAVAILABLE
    family_diagnostics: tuple[tuple[str, tuple[str, ...]], ...] = ()

    @property
    def available(self) -> bool:
        return self.status is EvidenceStatus.AVAILABLE


def prepare_semantic_method(method_ir: MethodIR, *,
                            limits: SemanticLimits | None = None) -> PreparedSemanticMethod:
    """Build CFG, reaching definitions and def-use once for reuse by metrics."""
    limits = limits or SemanticLimits()
    if method_ir.status != "analyzable" or method_ir.body is None:
        diagnostics = tuple(f"{item.code}: {item.message}" for item in method_ir.diagnostics)
        reason = diagnostics or ("method IR is not analyzable",)
        return PreparedSemanticMethod(method_ir.id, method_ir, EvidenceStatus.UNSUPPORTED,
                                      None, None, None, None, None,
                                      reason,
                                      liveness_status=EvidenceStatus.UNSUPPORTED,
                                      liveness_aware_status=EvidenceStatus.UNSUPPORTED,
                                      constant_propagation_status=EvidenceStatus.UNSUPPORTED,
                                      raw_expression_status=EvidenceStatus.UNSUPPORTED,
                                      constant_aware_status=EvidenceStatus.UNSUPPORTED,
                                      family_diagnostics=tuple(
                                          (family, reason) for family in (
                                              "liveness", "liveness_aware_def_use",
                                              "constant_propagation", "raw_expression",
                                              "constant_aware_expression")))
    try:
        cfg = build_cfg(method_ir, limits=limits.cfg)
        reaching = analyze_reaching_definitions(
            method_ir, cfg, limits=limits.reaching_definitions)
        chains = build_def_use_chains(method_ir, cfg, reaching, limits=limits.def_use)
        cfg_features = extract_cfg_features(cfg)
        du_features = extract_def_use_features(method_ir, cfg, reaching, chains)
    except ResourceLimitError as error:
        reason = (str(error),)
        return PreparedSemanticMethod(method_ir.id, method_ir,
                                      EvidenceStatus.RESOURCE_LIMIT, None, None,
                                      None, None, None, reason,
                                      liveness_status=EvidenceStatus.RESOURCE_LIMIT,
                                      liveness_aware_status=EvidenceStatus.RESOURCE_LIMIT,
                                      constant_propagation_status=EvidenceStatus.RESOURCE_LIMIT,
                                      raw_expression_status=EvidenceStatus.RESOURCE_LIMIT,
                                      constant_aware_status=EvidenceStatus.RESOURCE_LIMIT,
                                      family_diagnostics=tuple(
                                          (family, reason) for family in (
                                              "liveness", "liveness_aware_def_use",
                                              "constant_propagation", "raw_expression",
                                              "constant_aware_expression")))
    except CFGConstructionError as error:
        reason = tuple(f"{item.code}: {item.message}" for item in error.diagnostics)
        return PreparedSemanticMethod(method_ir.id, method_ir,
                                      EvidenceStatus.UNSUPPORTED, None, None,
                                      None, None, None, reason,
                                      liveness_status=EvidenceStatus.UNSUPPORTED,
                                      liveness_aware_status=EvidenceStatus.UNSUPPORTED,
                                      constant_propagation_status=EvidenceStatus.UNSUPPORTED,
                                      raw_expression_status=EvidenceStatus.UNSUPPORTED,
                                      constant_aware_status=EvidenceStatus.UNSUPPORTED,
                                      family_diagnostics=tuple(
                                          (family, reason) for family in (
                                              "liveness", "liveness_aware_def_use",
                                              "constant_propagation", "raw_expression",
                                              "constant_aware_expression")))
    family_diagnostics: list[tuple[str, tuple[str, ...]]] = []
    live_result = None
    live_status = EvidenceStatus.UNAVAILABLE
    live_features = None
    live_feature_status = EvidenceStatus.UNAVAILABLE
    cp_result = None
    cp_status = EvidenceStatus.UNAVAILABLE
    raw_features = None
    raw_status = EvidenceStatus.UNAVAILABLE
    constant_features = None
    constant_feature_status = EvidenceStatus.UNAVAILABLE

    try:
        live_result = analyze_liveness(method_ir, cfg, limits=limits.liveness)
        live_status = EvidenceStatus.AVAILABLE
    except ResourceLimitError as error:
        live_status = EvidenceStatus.RESOURCE_LIMIT
        family_diagnostics.append(("liveness", (str(error),)))
    except ValueError as error:
        live_status = EvidenceStatus.UNSUPPORTED
        family_diagnostics.append(("liveness", (str(error),)))

    try:
        cp_result = analyze_constant_propagation(
            method_ir, cfg, limits=limits.constant_propagation)
        cp_status = EvidenceStatus.AVAILABLE
    except ResourceLimitError as error:
        cp_status = EvidenceStatus.RESOURCE_LIMIT
        family_diagnostics.append(("constant_propagation", (str(error),)))
    except ValueError as error:
        cp_status = EvidenceStatus.UNSUPPORTED
        family_diagnostics.append(("constant_propagation", (str(error),)))

    try:
        raw_features = extract_raw_expression_features(method_ir, cfg)
        raw_status = EvidenceStatus.AVAILABLE
    except ResourceLimitError as error:
        raw_status = EvidenceStatus.RESOURCE_LIMIT
        family_diagnostics.append(("raw_expression", (str(error),)))
    except (ValueError, TypeError) as error:
        raw_status = EvidenceStatus.UNSUPPORTED
        family_diagnostics.append(("raw_expression", (str(error),)))

    if live_result is not None:
        try:
            live_features = extract_liveness_aware_features(
                method_ir, cfg, reaching, chains, live_result,
                constant_result=cp_result, original_features=du_features,
            )
            live_feature_status = EvidenceStatus.AVAILABLE
        except ResourceLimitError as error:
            live_feature_status = EvidenceStatus.RESOURCE_LIMIT
            family_diagnostics.append(("liveness_aware_def_use", (str(error),)))
        except ValueError as error:
            live_feature_status = EvidenceStatus.UNSUPPORTED
            family_diagnostics.append(("liveness_aware_def_use", (str(error),)))
    else:
        live_feature_status = live_status

    if cp_result is not None:
        try:
            constant_features = extract_constant_aware_features(method_ir, cfg, cp_result)
            constant_feature_status = EvidenceStatus.AVAILABLE
        except ResourceLimitError as error:
            constant_feature_status = EvidenceStatus.RESOURCE_LIMIT
            family_diagnostics.append(("constant_aware_expression", (str(error),)))
        except (ValueError, TypeError) as error:
            constant_feature_status = EvidenceStatus.UNSUPPORTED
            family_diagnostics.append(("constant_aware_expression", (str(error),)))
    else:
        constant_feature_status = cp_status

    return PreparedSemanticMethod(
        method_ir.id, method_ir, EvidenceStatus.AVAILABLE, cfg, reaching,
        chains, cfg_features, du_features,
        tuple(f"{item.code}: {item.message}" for item in chains.diagnostics),
        live_result, live_status, live_features, live_feature_status,
        cp_result, cp_status, raw_features, raw_status, constant_features,
        constant_feature_status, tuple(family_diagnostics),
    )


def _family_similarity(status_a: EvidenceStatus, status_b: EvidenceStatus,
                       family_a, family_b, *, family_name: str,
                       incomplete_a: bool = False, incomplete_b: bool = False) -> SimilarityEvidence:
    if status_a is not EvidenceStatus.AVAILABLE or status_b is not EvidenceStatus.AVAILABLE:
        statuses = (status_a, status_b)
        status = (EvidenceStatus.RESOURCE_LIMIT if EvidenceStatus.RESOURCE_LIMIT in statuses
                  else EvidenceStatus.UNSUPPORTED if EvidenceStatus.UNSUPPORTED in statuses
                  else EvidenceStatus.UNAVAILABLE)
        return SimilarityEvidence(None, status, f"{family_name} feature family is unavailable")
    if incomplete_a or incomplete_b:
        return SimilarityEvidence(None, EvidenceStatus.UNAVAILABLE,
                                  f"{family_name} evidence is incomplete")
    if family_a is None or family_b is None:
        return SimilarityEvidence(None, EvidenceStatus.UNAVAILABLE,
                                  f"{family_name} features are missing")
    counts_a = family_a.counts if hasattr(family_a, "counts") else family_a.filtered_counts
    counts_b = family_b.counts if hasattr(family_b, "counts") else family_b.filtered_counts
    if not counts_a and not counts_b:
        return SimilarityEvidence(None, EvidenceStatus.UNAVAILABLE,
                                  f"both methods have empty {family_name} evidence")
    return SimilarityEvidence(cosine_similarity_counts(counts_a, counts_b),
                              EvidenceStatus.AVAILABLE)


def compare_semantic_methods(prepared_a: PreparedSemanticMethod,
                             prepared_b: PreparedSemanticMethod) -> SemanticComparison:
    """Compare prepared methods without rerunning their static analyses."""
    for item in (prepared_a, prepared_b):
        if item.available and any(value is None for value in
                                  (item.cfg, item.reaching_definitions, item.def_use,
                                   item.cfg_features, item.def_use_features)):
            raise ValueError("available prepared method is missing analysis artifacts")
        if item.available and not (
                item.cfg.method_id == item.method_id
                and item.reaching_definitions.method_id == item.method_id
                and item.def_use.method_id == item.method_id):
            raise ValueError("prepared method and analysis identities do not match")
    failures = [item for item in (prepared_a, prepared_b) if not item.available]
    if failures:
        status = (EvidenceStatus.RESOURCE_LIMIT if any(
            item.status is EvidenceStatus.RESOURCE_LIMIT for item in failures)
                  else EvidenceStatus.UNSUPPORTED)
        reason = "; ".join(message for item in failures for message in item.diagnostics)
        evidence = SimilarityEvidence(None, status, reason)
        empty = MappingProxyType({})
        base = SemanticComparison(evidence, evidence, evidence, evidence,
                                  empty, empty, empty, empty, empty, empty,
                                  tuple(message for item in failures for message in item.diagnostics))
    else:
        base = compare_feature_sets(prepared_a.cfg_features, prepared_b.cfg_features,
                                    prepared_a.def_use_features, prepared_b.def_use_features)
    live_score = _family_similarity(
        prepared_a.liveness_aware_status, prepared_b.liveness_aware_status,
        prepared_a.liveness_aware_features, prepared_b.liveness_aware_features,
        family_name="liveness-aware def-use",
        incomplete_a=bool(prepared_a.liveness_aware_features
                          and prepared_a.liveness_aware_features.undefined_use_count),
        incomplete_b=bool(prepared_b.liveness_aware_features
                          and prepared_b.liveness_aware_features.undefined_use_count),
    )
    raw_score = _family_similarity(
        prepared_a.raw_expression_status, prepared_b.raw_expression_status,
        prepared_a.raw_expression_features, prepared_b.raw_expression_features,
        family_name="raw expression",
    )
    constant_score = _family_similarity(
        prepared_a.constant_aware_status, prepared_b.constant_aware_status,
        prepared_a.constant_aware_expression_features,
        prepared_b.constant_aware_expression_features,
        family_name="constant-aware expression",
    )
    family_messages = tuple(
        f"{family}: {message}"
        for item in (prepared_a, prepared_b)
        for family, messages in item.family_diagnostics
        for message in messages
    )
    return replace(
        base,
        liveness_aware_def_use_similarity=live_score,
        raw_expression_similarity=raw_score,
        constant_aware_expression_similarity=constant_score,
        liveness_aware_features_a=prepared_a.liveness_aware_features,
        liveness_aware_features_b=prepared_b.liveness_aware_features,
        raw_expression_features_a=prepared_a.raw_expression_features,
        raw_expression_features_b=prepared_b.raw_expression_features,
        constant_aware_features_a=prepared_a.constant_aware_expression_features,
        constant_aware_features_b=prepared_b.constant_aware_expression_features,
        diagnostics=base.diagnostics + family_messages,
    )
