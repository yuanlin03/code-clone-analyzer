"""Normalized method-level CFG and def-use clone features.

The vectors are frequency projections, not graph-isomorphism tests or proofs
of program equivalence. Keys deliberately omit source and symbol identities.
"""

from collections import Counter
from dataclasses import dataclass
from enum import Enum
from types import MappingProxyType
from typing import Hashable, Mapping

from .cfg import ControlFlowGraph, NodeKind, validate_cfg
from .constant_propagation import (
    BooleanConstant, ConstantEnvironment, ConstantPropagationResult,
    EvaluationStatus, ExpressionObservation, IntConstant, UnknownValue,
    evaluate_expression,
)
from .def_use import DefUseResult
from .ir import (
    Assignment, Binary, BooleanLiteral, Declaration, Expression,
    IntLiteral, MethodIR, Parenthesized, Return, SourceSpan, Unary, Update,
    VariableRef, VariableId,
)
from .liveness import LivenessResult, WriteLiveness
from .reaching_definitions import DefinitionKind, ReachingDefinitionsResult, _cfg_signature
from .similarity import cosine_similarity_counts


FeatureKey = tuple[Hashable, ...]


def _readonly_counts(counts: Counter) -> Mapping:
    return MappingProxyType(dict(sorted(counts.items(), key=lambda item: repr(item[0]))))


def _expr_shape(expression: Expression | None) -> tuple:
    if expression is None:
        return ("NONE",)
    if isinstance(expression, IntLiteral):
        return ("INT",)
    if isinstance(expression, BooleanLiteral):
        return ("BOOLEAN",)
    if isinstance(expression, VariableRef):
        return ("VARIABLE",)
    if isinstance(expression, Parenthesized):
        return ("PAREN", _expr_shape(expression.expression))
    if isinstance(expression, Unary):
        return ("UNARY", expression.operator, _expr_shape(expression.operand))
    if isinstance(expression, Binary):
        return ("BINARY", expression.operator, _expr_shape(expression.left),
                _expr_shape(expression.right))
    raise TypeError(f"unsupported expression: {type(expression).__name__}")


def _node_label(node) -> tuple:
    kind = node.kind
    statement = node.statement
    if kind is NodeKind.ENTRY:
        return ("ENTRY",)
    if kind is NodeKind.EXIT:
        return ("EXIT",)
    if kind in {NodeKind.DECLARATION, NodeKind.UNINITIALIZED_DECLARATION}:
        return ("DECLARATION", "INITIALIZED" if kind is NodeKind.DECLARATION else "UNINITIALIZED",
                _expr_shape(node.expression))
    if kind is NodeKind.ASSIGNMENT:
        return ("ASSIGNMENT", statement.operator, _expr_shape(node.expression))
    if kind is NodeKind.UPDATE:
        return ("UPDATE", statement.operator, bool(statement.prefix))
    if kind in {NodeKind.CONDITION, NodeKind.LOOP_CONDITION}:
        return ("CONDITION" if kind is NodeKind.CONDITION else "LOOP_CONDITION",
                _expr_shape(node.expression))
    if kind is NodeKind.RETURN:
        return ("RETURN", _expr_shape(node.expression))
    if kind is NodeKind.BREAK:
        return ("BREAK",)
    if kind is NodeKind.CONTINUE:
        return ("CONTINUE",)
    if kind is NodeKind.EMPTY:
        return ("EMPTY",)
    if kind is NodeKind.EXPRESSION:
        return ("EXPRESSION", _expr_shape(node.expression))
    raise ValueError(f"unknown CFG node kind: {kind}")


@dataclass(frozen=True, slots=True)
class CFGFeatures:
    node_counts: Mapping[FeatureKey, int]
    edge_counts: Mapping[FeatureKey, int]
    reachable_node_count: int
    reachable_edge_count: int


def extract_cfg_features(cfg: ControlFlowGraph) -> CFGFeatures:
    """Count normalized labels and labelled directed edges on reachable CFG.

    Entry and Exit sentinels, and edges sourced at Entry, are excluded so
    shared scaffolding does not dominate small methods. Edges into Exit remain
    represented using its normalized sentinel label. Empty statement nodes are
    retained because they can distinguish explicit control structure.
    """
    validate_cfg(cfg)
    active = set(cfg.reachable_node_ids)

    labels = {node.id: _node_label(node) for node in cfg.nodes if node.id in active}
    nodes = Counter(label for ident, label in labels.items()
                    if ident not in {cfg.entry_id, cfg.exit_id})
    edges: Counter[FeatureKey] = Counter()
    for edge in cfg.edges:
        if edge.source not in active or edge.target not in active or edge.source == cfg.entry_id:
            continue
        edges[(labels[edge.source], edge.kind.value.upper(), labels[edge.target])] += 1
    return CFGFeatures(_readonly_counts(nodes), _readonly_counts(edges),
                       len(nodes), sum(edges.values()))


@dataclass(frozen=True, slots=True)
class DefUseFeatures:
    counts: Mapping[FeatureKey, int]
    reachable_definition_count: int
    reachable_use_count: int
    edge_count: int
    undefined_use_count: int
    unavailable_use_count: int
    diagnostics: tuple[str, ...] = ()


def _producer_role(definition, cfg, variable_by_id) -> tuple:
    variable = variable_by_id[definition.variable]
    if definition.kind is DefinitionKind.PARAMETER:
        return ("PARAMETER", definition.parameter_index, variable.type_name)
    node = cfg.nodes[definition.node_id]
    statement = node.statement
    if isinstance(statement, Declaration):
        return ("DECLARATION", variable.type_name, _expr_shape(statement.initializer))
    if isinstance(statement, Assignment):
        return ("ASSIGNMENT", statement.operator, variable.type_name,
                _expr_shape(statement.value))
    if isinstance(statement, Update):
        return ("UPDATE", statement.operator, variable.type_name)
    return (definition.kind.value.upper(), variable.type_name)


def extract_def_use_features(
    method_ir: MethodIR,
    cfg: ControlFlowGraph,
    reaching_result: ReachingDefinitionsResult,
    def_use_result: DefUseResult,
    *,
    excluded_node_ids: frozenset[int] = frozenset(),
) -> DefUseFeatures:
    """Project actual same-VariableId def-use edges into normalized roles."""
    if not (method_ir.id == cfg.method_id == reaching_result.method_id == def_use_result.method_id):
        raise ValueError("method and analysis identities do not match")
    validate_cfg(cfg, method=method_ir)
    if reaching_result.cfg_signature != _cfg_signature(cfg):
        raise ValueError("reaching-definitions result belongs to a different CFG")
    variable_by_id = {variable.id: variable for variable in method_ir.variables}
    definitions = {definition.id: definition for definition in reaching_result.definitions}
    uses = {use.id: use for use in def_use_result.uses}
    counts: Counter[FeatureKey] = Counter()
    active = set(cfg.reachable_node_ids)
    reachable_definitions = {
        definition.id for definition in reaching_result.definitions
        if definition.node_id in active or definition.kind is DefinitionKind.PARAMETER
    }
    reachable_uses = [use for use in def_use_result.uses if use.reachable]
    for edge in def_use_result.edges:
        definition, use = definitions[edge.definition_id], uses[edge.use_id]
        if not use.reachable or definition.id not in reachable_definitions:
            continue
        if definition.node_id in excluded_node_ids or use.node_id in excluded_node_ids:
            continue
        if definition.variable != use.variable:
            raise ValueError("def-use edge endpoints have different VariableIds")
        use_role = (use.context.upper(), use.operator_path, use.operand_path,
                    variable_by_id[use.variable].type_name)
        # Equality of the source/use CFG node is an actual static-site fact.
        # In the current IR, a write and read in one statement are ordered
        # read-before-write, so such a reaching edge can only arrive through
        # a CFG cycle (for example, a loop back edge).
        site_relation = ("SAME_NODE" if definition.node_id == use.node_id
                         else "DIFFERENT_NODES")
        counts[(_producer_role(definition, cfg, variable_by_id),
                 site_relation, use_role)] += 1
    return DefUseFeatures(
        _readonly_counts(counts), len(reachable_definitions), len(reachable_uses),
        sum(counts.values()), len(def_use_result.uses_without_definitions),
        len(def_use_result.unavailable_use_ids),
        tuple(f"{item.code}: {item.message}" for item in def_use_result.diagnostics),
    )


@dataclass(frozen=True, slots=True)
class FilterExplanation:
    node_id: int
    span: SourceSpan
    filtered: bool
    reason: str


@dataclass(frozen=True, slots=True)
class LivenessAwareDefUseFeatures:
    original_counts: Mapping[FeatureKey, int]
    filtered_counts: Mapping[FeatureKey, int]
    filtered_node_ids: tuple[int, ...]
    filtered_nodes: tuple[FilterExplanation, ...]
    candidate_explanations: tuple[FilterExplanation, ...]
    reachable_definition_count: int
    reachable_use_count: int
    original_edge_count: int
    filtered_edge_count: int
    removed_feature_occurrences: int
    undefined_use_count: int
    diagnostics: tuple[str, ...]


_PURE_UNARY = {"!", "+", "-"}
_PURE_BINARY = {
    "+", "-", "*", "/", "%", "<", "<=", ">", ">=", "==", "!=",
    "&&", "||", "&", "|", "^",
}


def _walk_expression(expression: Expression, depth: int = 0):
    if depth > 256:
        raise ValueError("expression feature traversal exceeds the supported depth 256")
    yield expression
    if isinstance(expression, Parenthesized):
        yield from _walk_expression(expression.expression, depth + 1)
    elif isinstance(expression, Unary):
        yield from _walk_expression(expression.operand, depth + 1)
    elif isinstance(expression, Binary):
        yield from _walk_expression(expression.left, depth + 1)
        yield from _walk_expression(expression.right, depth + 1)


def _expression_is_supported_pure(expression: Expression) -> bool:
    for item in _walk_expression(expression):
        if isinstance(item, (IntLiteral, BooleanLiteral, VariableRef)):
            continue
        if isinstance(item, Parenthesized):
            continue
        if isinstance(item, Unary) and item.operator in _PURE_UNARY:
            continue
        if isinstance(item, Binary) and item.operator in _PURE_BINARY:
            continue
        return False
    return True


def _observation_index(
    observations: tuple[ExpressionObservation, ...],
) -> Mapping[tuple[int, SourceSpan], ExpressionObservation]:
    return MappingProxyType({(item.node_id, item.span): item for item in observations})


def _observation_for(
    observations: Mapping[tuple[int, SourceSpan], ExpressionObservation],
    node_id: int, expression: Expression,
) -> ExpressionObservation | None:
    return observations.get((node_id, expression.span))


def _safe_expression_evidence(expression: Expression, node_id: int,
                              observations: Mapping[tuple[int, SourceSpan], ExpressionObservation]) -> tuple[bool, str]:
    if not _expression_is_supported_pure(expression):
        return False, "expression contains an unsupported or impure form"
    for item in _walk_expression(expression):
        observation = _observation_for(observations, node_id, item)
        if observation is None:
            return False, "converged constant-evaluation evidence is unavailable"
        if observation.evaluation.status is not EvaluationStatus.NORMAL:
            status = observation.evaluation.status.value
            return False, f"expression evaluation is {status}, not proven pure and non-throwing"
    return True, "supported scalar expression; all converged evaluations are normal"


def extract_liveness_aware_features(
    method_ir: MethodIR,
    cfg: ControlFlowGraph,
    reaching_result: ReachingDefinitionsResult,
    def_use_result: DefUseResult,
    liveness_result: LivenessResult,
    *,
    constant_result: ConstantPropagationResult | None = None,
    original_features: DefUseFeatures | None = None,
) -> LivenessAwareDefUseFeatures:
    """Project existing def-use edges after a conservative one-pass filter.

    This never changes an analysis artifact or adds replacement dependence
    edges. Safety requires converged normal-status observations from constant
    propagation; missing observations cause candidate retention.
    """
    identities = (method_ir.id, cfg.method_id, reaching_result.method_id,
                  def_use_result.method_id, liveness_result.method_id)
    if len(set(identities)) != 1:
        raise ValueError("method and liveness/def-use analysis identities do not match")
    validate_cfg(cfg, method=method_ir)
    if reaching_result.cfg_signature != _cfg_signature(cfg):
        raise ValueError("reaching-definitions result belongs to a different CFG")
    if liveness_result.cfg_signature != _cfg_signature(cfg):
        raise ValueError("liveness result belongs to a different CFG")
    if not reaching_result.converged or not liveness_result.converged:
        raise ValueError("liveness-aware features require converged reaching definitions and liveness")
    if constant_result is not None and (
            constant_result.method_id != method_ir.id
            or constant_result.cfg_signature != _cfg_signature(cfg)
            or not constant_result.converged):
        raise ValueError("constant-propagation observations belong to a different or incomplete analysis")
    if original_features is None:
        original_features = extract_def_use_features(
            method_ir, cfg, reaching_result, def_use_result)

    observations = _observation_index(
        constant_result.expression_observations if constant_result else ())
    writes_by_node: dict[int, list[WriteLiveness]] = {}
    for write in liveness_result.write_liveness:
        writes_by_node.setdefault(write.node_id, []).append(write)
    uses_by_node: dict[int, list] = {}
    for use in def_use_result.uses:
        if use.reachable:
            uses_by_node.setdefault(use.node_id, []).append(use)
    no_definition = set(def_use_result.uses_without_definitions)
    explanations: list[FilterExplanation] = []
    filtered: list[FilterExplanation] = []
    active = set(cfg.reachable_node_ids)

    # Reaching definitions is a may-analysis. A nonempty set can still mean
    # that a read is uninitialized on some path. Existing constant propagation
    # marks this situation as MAY_BE_UNINITIALIZED; require normal evaluation
    # evidence before filtering a candidate that depends on such a read.
    uncertain_read_nodes = {
        observation.node_id
        for observation in (constant_result.expression_observations if constant_result else ())
        if observation.node_id in active
        and observation.evaluation.status is EvaluationStatus.MAY_BE_UNINITIALIZED
    }
    definitions_by_id = reaching_result.definitions_by_id
    variables_with_reachable_uninitialized_declaration = {
        node.statement.variable
        for node in cfg.nodes
        if node.id in active and isinstance(node.statement, Declaration)
        and node.statement.initializer is None
    }

    for node_id in sorted(writes_by_node):
        node_writes = writes_by_node[node_id]
        candidates = [item for item in node_writes if item.dead_value_candidate]
        if not candidates:
            continue
        node = cfg.nodes[node_id]
        statement = node.statement
        expression = None
        if node_id not in active:
            reason = "write node is entry-unreachable"
        elif len(node_writes) != 1 or len(candidates) != 1:
            reason = "filtering requires one write and every write to be a dead-value candidate"
        elif isinstance(statement, Declaration) and statement.initializer is not None:
            expression = statement.initializer
            reason = ""
        elif isinstance(statement, Assignment) and statement.operator == "=":
            expression = statement.value
            reason = ""
        else:
            reason = "only initialized local declarations and simple assignments are eligible"
        candidate = candidates[0]
        if expression is None:
            explanations.append(FilterExplanation(node_id, node.span or method_ir.span, False, reason))
            continue
        if (candidate.write_occurrence_index != 0
                or len(node.effects.writes) != 1
                or candidate.variable != node.effects.writes[0].variable):
            reason = "write occurrence identity does not match the single supported write"
        else:
            unresolved = [use for use in uses_by_node.get(node_id, ())
                          if use.id in no_definition]
            if unresolved:
                reason = "node has a reachable read without a reaching definition"
            elif constant_result is None:
                reason = "converged initialization evidence is unavailable"
            elif any(use.node_id in uncertain_read_nodes for use in uses_by_node.get(node_id, ())):
                reason = "a reachable read may be uninitialized on some path"
            elif any(use.variable in variables_with_reachable_uninitialized_declaration
                     for use in uses_by_node.get(node_id, ())):
                reason = "read initialization is uncertain because the local has an uninitialized declaration"
            elif any(
                len(def_use_result.definitions_reaching_use.get(use.id, ())) != 1
                or definitions_by_id[def_use_result.definitions_reaching_use[use.id][0]].kind
                not in {DefinitionKind.PARAMETER, DefinitionKind.INITIALIZED_DECLARATION,
                       DefinitionKind.ASSIGNMENT, DefinitionKind.COMPOUND_ASSIGNMENT,
                       DefinitionKind.INCREMENT_DECREMENT}
                for use in uses_by_node.get(node_id, ())
            ):
                reason = "read initialization is uncertain across reaching definitions"
            else:
                safe, safety_reason = _safe_expression_evidence(expression, node_id, observations)
                if safe:
                    reason = safety_reason
                    decision = FilterExplanation(node_id, node.span or method_ir.span, True, reason)
                    explanations.append(decision)
                    filtered.append(decision)
                    continue
                reason = safety_reason
        explanations.append(FilterExplanation(node_id, node.span or method_ir.span, False, reason))

    excluded = frozenset(item.node_id for item in filtered)
    projected = extract_def_use_features(
        method_ir, cfg, reaching_result, def_use_result,
        excluded_node_ids=excluded,
    )
    original_occurrences = sum(original_features.counts.values())
    filtered_occurrences = sum(projected.counts.values())
    diagnostics = original_features.diagnostics
    return LivenessAwareDefUseFeatures(
        original_features.counts, projected.counts,
        tuple(item.node_id for item in filtered), tuple(filtered),
        tuple(explanations), original_features.reachable_definition_count,
        original_features.reachable_use_count, original_features.edge_count,
        projected.edge_count, max(0, original_occurrences - filtered_occurrences),
        original_features.undefined_use_count, diagnostics,
    )


@dataclass(frozen=True, slots=True)
class ExpressionFold:
    node_id: int
    span: SourceSpan
    context: str
    constant: tuple
    reason: str


@dataclass(frozen=True, slots=True)
class ExpressionFeatures:
    counts: Mapping[FeatureKey, int]
    expression_count: int
    folds: tuple[ExpressionFold, ...]
    diagnostics: tuple[str, ...] = ()


def _expression_type(expression: Expression, variable_types: Mapping[VariableId, str]) -> str | None:
    if isinstance(expression, IntLiteral):
        return "int"
    if isinstance(expression, BooleanLiteral):
        return "boolean"
    if isinstance(expression, VariableRef):
        return variable_types.get(expression.variable)
    if isinstance(expression, Parenthesized):
        return _expression_type(expression.expression, variable_types)
    if isinstance(expression, Unary):
        return "boolean" if expression.operator == "!" else "int"
    if isinstance(expression, Binary):
        if expression.operator in {"<", "<=", ">", ">=", "==", "!=", "&&", "||"}:
            return "boolean"
        left_type = _expression_type(expression.left, variable_types)
        right_type = _expression_type(expression.right, variable_types)
        return left_type if left_type == right_type else None
    return None


def _constant_feature(value: IntConstant | BooleanConstant) -> tuple:
    if isinstance(value, IntConstant):
        return ("CONST_INT", value.value, "int")
    return ("CONST_BOOLEAN", value.value, "boolean")


def _parameter_positions(method_ir: MethodIR) -> dict[VariableId, int]:
    return {variable: index for index, variable in enumerate(method_ir.parameters)}


def _raw_expression_node(expression: Expression, method_ir: MethodIR,
                         variable_types: Mapping[VariableId, str],
                         positions: Mapping[VariableId, int],
                         observations: Mapping[tuple[int, SourceSpan], ExpressionObservation],
                         node_id: int, raw_environment: ConstantEnvironment,
                         depth: int = 0) -> tuple:
    if depth > 256:
        raise ValueError("expression feature traversal exceeds depth 256")
    expression_type = _expression_type(expression, variable_types)
    if isinstance(expression, VariableRef):
        if expression.variable in positions:
            role = ("PARAMETER", positions[expression.variable], expression_type)
        else:
            role = ("LOCAL", expression_type)
        return ("VARIABLE", expression_type, role)
    if isinstance(expression, IntLiteral):
        observation = _observation_for(observations, node_id, expression)
        evaluation = (observation.evaluation if observation else
                      evaluate_expression(expression, raw_environment,
                                          variable_types=variable_types))
        value = evaluation.value
        if isinstance(value, IntConstant) and evaluation.status is EvaluationStatus.NORMAL:
            return ("INT_LITERAL", value.value, "int")
        return ("INT_LITERAL_UNSUPPORTED", expression.spelling, "int")
    if isinstance(expression, BooleanLiteral):
        return ("BOOLEAN_LITERAL", expression.value, "boolean")
    if isinstance(expression, Parenthesized):
        return ("PAREN", expression_type,
                _raw_expression_node(expression.expression, method_ir, variable_types,
                                     positions, observations, node_id, raw_environment, depth + 1))
    if isinstance(expression, Unary):
        return ("UNARY", expression.operator, expression_type,
                _raw_expression_node(expression.operand, method_ir, variable_types,
                                     positions, observations, node_id, raw_environment, depth + 1))
    if isinstance(expression, Binary):
        return ("BINARY", expression.operator, expression_type,
                _raw_expression_node(expression.left, method_ir, variable_types,
                                     positions, observations, node_id, raw_environment, depth + 1),
                _raw_expression_node(expression.right, method_ir, variable_types,
                                     positions, observations, node_id, raw_environment, depth + 1))
    raise TypeError(f"unsupported expression IR: {type(expression).__name__}")


def _constant_expression_node(expression: Expression, method_ir: MethodIR,
                              variable_types: Mapping[VariableId, str],
                              positions: Mapping[VariableId, int],
                              observations: Mapping[tuple[int, SourceSpan], ExpressionObservation],
                              raw_environment: ConstantEnvironment,
                              node_id: int, context: str,
                              folds: list[ExpressionFold], depth: int = 0) -> tuple:
    if depth > 256:
        raise ValueError("expression feature traversal exceeds depth 256")
    observation = _observation_for(observations, node_id, expression)
    if (observation is not None
            and observation.evaluation.status is EvaluationStatus.NORMAL
            and isinstance(observation.evaluation.value, (IntConstant, BooleanConstant))):
        constant = _constant_feature(observation.evaluation.value)
        if not isinstance(expression, (IntLiteral, BooleanLiteral)):
            folds.append(ExpressionFold(
                node_id, expression.span, context, constant,
                "converged typed constant with normal supported evaluation",
            ))
        return constant
    expression_type = _expression_type(expression, variable_types)
    if isinstance(expression, VariableRef):
        role = (("PARAMETER", positions[expression.variable], expression_type)
                if expression.variable in positions else ("LOCAL", expression_type))
        return ("VARIABLE", expression_type, role)
    if isinstance(expression, IntLiteral):
        return _raw_expression_node(
            expression, method_ir, variable_types, positions, observations, node_id,
            raw_environment, depth,
        )
    if isinstance(expression, BooleanLiteral):
        return ("BOOLEAN_LITERAL", expression.value, "boolean")
    if isinstance(expression, Parenthesized):
        return ("PAREN", expression_type,
                _constant_expression_node(expression.expression, method_ir,
                                          variable_types, positions, observations,
                                          raw_environment, node_id,
                                          context, folds, depth + 1))
    if isinstance(expression, Unary):
        return ("UNARY", expression.operator, expression_type,
                _constant_expression_node(expression.operand, method_ir,
                                          variable_types, positions, observations,
                                          raw_environment, node_id,
                                          context, folds, depth + 1))
    if isinstance(expression, Binary):
        return ("BINARY", expression.operator, expression_type,
                _constant_expression_node(expression.left, method_ir,
                                          variable_types, positions, observations,
                                          raw_environment, node_id,
                context, folds, depth + 1),
                _constant_expression_node(expression.right, method_ir,
                                          variable_types, positions, observations,
                                          raw_environment, node_id,
                                          context, folds, depth + 1))
    raise TypeError(f"unsupported expression IR: {type(expression).__name__}")


def _expression_roots(cfg: ControlFlowGraph):
    active = set(cfg.reachable_node_ids)
    roots = []
    for node in cfg.nodes:
        if node.id not in active or node.expression is None:
            continue
        if node.kind is NodeKind.RETURN:
            roots.append((node.id, "RETURN", node.expression))
        elif node.kind in {NodeKind.CONDITION, NodeKind.LOOP_CONDITION}:
            roots.append((node.id, "CONDITION", node.expression))
    return tuple(roots)


def extract_raw_expression_features(
    method_ir: MethodIR,
    cfg: ControlFlowGraph,
    constant_result: ConstantPropagationResult | None = None,
) -> ExpressionFeatures:
    """Normalize reachable return and lowered condition expression roots."""
    return _extract_expression_features(method_ir, cfg, constant_result,
                                        constant_aware=False)


def extract_constant_aware_features(
    method_ir: MethodIR,
    cfg: ControlFlowGraph,
    constant_result: ConstantPropagationResult,
) -> ExpressionFeatures:
    """Fold only converged, typed constants with normal evaluation status."""
    return _extract_expression_features(method_ir, cfg, constant_result,
                                        constant_aware=True)


def _extract_expression_features(method_ir: MethodIR, cfg: ControlFlowGraph,
                                 constant_result: ConstantPropagationResult | None,
                                 *, constant_aware: bool) -> ExpressionFeatures:
    if method_ir.id != cfg.method_id or (constant_result is not None
                                         and constant_result.method_id != method_ir.id):
        raise ValueError("method, CFG and constant-propagation identities do not match")
    if constant_aware and constant_result is None:
        raise ValueError("constant-aware expression features require converged constant propagation")
    validate_cfg(cfg, method=method_ir)
    if constant_result is not None and (
            constant_result.cfg_signature != _cfg_signature(cfg)
            or not constant_result.converged):
        raise ValueError("constant-propagation result is incomplete or belongs to a different CFG")
    variable_types = {variable.id: variable.type_name for variable in method_ir.variables}
    raw_environment = ConstantEnvironment(True)
    counts: Counter[FeatureKey] = Counter()
    folds: list[ExpressionFold] = []
    observations = _observation_index(
        constant_result.expression_observations if constant_result else ())
    positions = _parameter_positions(method_ir)
    roots = _expression_roots(cfg)
    for node_id, context, expression in roots:
        if constant_aware:
            normalized = _constant_expression_node(
                expression, method_ir, variable_types,
                positions, observations, raw_environment, node_id,
                context, folds,
            )
        else:
            normalized = _raw_expression_node(
                expression, method_ir, variable_types, positions,
                observations, node_id, raw_environment,
            )
        counts[(context, normalized)] += 1
    diagnostics = (tuple(dict.fromkeys(
        f"{item.code}: {item.message}" for item in constant_result.diagnostics))
        if constant_result is not None else ())
    return ExpressionFeatures(_readonly_counts(counts), len(roots),
                              tuple(folds), diagnostics)


class EvidenceStatus(str, Enum):
    AVAILABLE = "available"
    UNAVAILABLE = "unavailable"
    UNSUPPORTED = "unsupported"
    RESOURCE_LIMIT = "resource_limit"


@dataclass(frozen=True, slots=True)
class SimilarityEvidence:
    score: float | None
    status: EvidenceStatus
    reason: str | None = None


def _vector_similarity(a: Mapping, b: Mapping, *, family: str) -> SimilarityEvidence:
    if not a and not b:
        return SimilarityEvidence(None, EvidenceStatus.UNAVAILABLE,
                                  f"both methods have empty {family} evidence")
    return SimilarityEvidence(cosine_similarity_counts(a, b), EvidenceStatus.AVAILABLE)


@dataclass(frozen=True, slots=True)
class SemanticComparison:
    cfg_node_similarity: SimilarityEvidence
    cfg_edge_similarity: SimilarityEvidence
    cfg_similarity: SimilarityEvidence
    def_use_similarity: SimilarityEvidence
    cfg_node_counts_a: Mapping
    cfg_node_counts_b: Mapping
    cfg_edge_counts_a: Mapping
    cfg_edge_counts_b: Mapping
    def_use_counts_a: Mapping
    def_use_counts_b: Mapping
    diagnostics: tuple[str, ...] = ()
    liveness_aware_def_use_similarity: SimilarityEvidence | None = None
    raw_expression_similarity: SimilarityEvidence | None = None
    constant_aware_expression_similarity: SimilarityEvidence | None = None
    liveness_aware_features_a: LivenessAwareDefUseFeatures | None = None
    liveness_aware_features_b: LivenessAwareDefUseFeatures | None = None
    raw_expression_features_a: ExpressionFeatures | None = None
    raw_expression_features_b: ExpressionFeatures | None = None
    constant_aware_features_a: ExpressionFeatures | None = None
    constant_aware_features_b: ExpressionFeatures | None = None


def compare_feature_sets(cfg_a: CFGFeatures, cfg_b: CFGFeatures,
                         du_a: DefUseFeatures, du_b: DefUseFeatures) -> SemanticComparison:
    """Compare independent frequency vectors; no combined global score."""
    node = _vector_similarity(cfg_a.node_counts, cfg_b.node_counts, family="CFG node")
    edge = _vector_similarity(cfg_a.edge_counts, cfg_b.edge_counts, family="CFG edge")
    available = [item.score for item in (node, edge) if item.score is not None]
    combined = (SimilarityEvidence(sum(available) / len(available), EvidenceStatus.AVAILABLE)
                if available else SimilarityEvidence(None, EvidenceStatus.UNAVAILABLE,
                                                      "both CFG components have empty evidence"))
    if du_a.undefined_use_count or du_b.undefined_use_count:
        dependence = SimilarityEvidence(
            None, EvidenceStatus.UNAVAILABLE,
            "def-use evidence is incomplete because a reachable use lacks a reaching definition",
        )
    else:
        dependence = _vector_similarity(du_a.counts, du_b.counts, family="def-use")
    diagnostics = tuple(dict.fromkeys(du_a.diagnostics + du_b.diagnostics))
    return SemanticComparison(node, edge, combined, dependence,
                              cfg_a.node_counts, cfg_b.node_counts,
                              cfg_a.edge_counts, cfg_b.edge_counts,
                              du_a.counts, du_b.counts, diagnostics)
