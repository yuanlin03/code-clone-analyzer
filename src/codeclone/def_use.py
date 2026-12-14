"""Deterministic variable-use occurrences and reaching-definition edges."""

from dataclasses import dataclass
from types import MappingProxyType
from typing import Mapping

from .cfg import CFGNode, ControlFlowGraph, validate_cfg
from .dataflow import AnalysisDirection
from .ir import (
    Assignment, Binary, Declaration, Diagnostic, Expression, ExpressionStatement,
    IntLiteral, BooleanLiteral, MethodIR, MethodId, Parenthesized, ReadOccurrence,
    Return, SourceSpan, Unary, Update, VariableId, VariableRef,
)
from .reaching_definitions import (
    Definition, DefinitionId, ReachingDefinitionsResult, _cfg_signature,
)
from .resources import ResourceLimitError


@dataclass(frozen=True, slots=True, order=True)
class UseId:
    method_id: MethodId
    index: int


@dataclass(frozen=True, slots=True)
class UseOccurrence:
    id: UseId
    variable: VariableId
    node_id: int
    span: SourceSpan
    statement_span: SourceSpan
    occurrence_index: int
    context: str
    operand_path: tuple[int, ...]
    operator_path: tuple[str, ...]
    reachable: bool


@dataclass(frozen=True, slots=True, order=True)
class DefUseEdge:
    definition_id: DefinitionId
    use_id: UseId


@dataclass(frozen=True, slots=True)
class DefUseLimits:
    max_edges_per_method: int = 20_000
    max_use_occurrences_per_method: int = 20_000

    def __post_init__(self):
        for name in ("max_edges_per_method", "max_use_occurrences_per_method"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                raise ValueError(f"{name} must be a positive integer")


@dataclass(frozen=True, slots=True)
class DefUseResult:
    method_id: MethodId
    definitions: tuple[Definition, ...]
    uses: tuple[UseOccurrence, ...]
    edges: tuple[DefUseEdge, ...]
    definitions_reaching_use: Mapping[UseId, tuple[DefinitionId, ...]]
    uses_reached_by_definition: Mapping[DefinitionId, tuple[UseId, ...]]
    uses_without_definitions: tuple[UseId, ...]
    unavailable_use_ids: tuple[UseId, ...]
    diagnostics: tuple[Diagnostic, ...]


@dataclass(frozen=True, slots=True)
class _ReadPart:
    variable: VariableId
    span: SourceSpan
    context: str
    operand_path: tuple[int, ...]
    operator_path: tuple[str, ...]


def _expression_reads(expression: Expression, context: str,
                      operand_path: tuple[int, ...] = (),
                      operator_path: tuple[str, ...] = ()) -> tuple[_ReadPart, ...]:
    if isinstance(expression, VariableRef):
        return (_ReadPart(expression.variable, expression.span, context,
                          operand_path, operator_path),)
    if isinstance(expression, (IntLiteral, BooleanLiteral)):
        return ()
    if isinstance(expression, Parenthesized):
        return _expression_reads(expression.expression, context,
                                 operand_path + (0,), operator_path)
    if isinstance(expression, Unary):
        return _expression_reads(expression.operand, context,
                                 operand_path + (0,), operator_path + (expression.operator,))
    if isinstance(expression, Binary):
        return (_expression_reads(expression.left, context, operand_path + (0,),
                                  operator_path + (expression.operator,))
                + _expression_reads(expression.right, context, operand_path + (1,),
                                    operator_path + (expression.operator,)))
    raise TypeError(f"unknown expression IR: {type(expression).__name__}")


def _node_read_parts(node: CFGNode) -> tuple[_ReadPart, ...]:
    statement = node.statement
    if statement is None:
        parts = (_expression_reads(node.expression, "condition")
                 if node.expression is not None else ())
    elif isinstance(statement, Declaration):
        parts = (_expression_reads(statement.initializer, "declaration_initializer")
                 if statement.initializer is not None else ())
    elif isinstance(statement, Assignment):
        prefix = ()
        if statement.operator != "=":
            prefix = (_ReadPart(statement.target.variable, statement.target.span,
                                "compound_assignment_target", (), (statement.operator,)),)
        parts = prefix + _expression_reads(statement.value, "assignment_value")
    elif isinstance(statement, Update):
        parts = (_ReadPart(statement.target.variable, statement.target.span,
                           "update_target", (), (statement.operator,)),)
    elif isinstance(statement, Return):
        parts = (_expression_reads(statement.value, "return_value")
                 if statement.value is not None else ())
    elif isinstance(statement, ExpressionStatement):
        parts = _expression_reads(statement.expression, "expression_statement")
    else:
        parts = ()
    actual = tuple((part.variable, part.span) for part in parts)
    expected = tuple((read.variable, read.span) for read in node.effects.reads)
    if actual != expected:
        raise ValueError(f"read occurrences in CFG node {node.id} disagree with its IR effects")
    return parts


def build_def_use_chains(
    method_ir: MethodIR,
    cfg: ControlFlowGraph,
    reaching_result: ReachingDefinitionsResult,
    *,
    limits: DefUseLimits | None = None,
) -> DefUseResult:
    """Connect each reachable local read with same-variable reaching sites.

    The current IR's statement effects evaluate all reads before writes for a
    statement (including compound assignment and increment/decrement). Reads
    are therefore resolved against the node IN fact, then the node's writes
    are only relevant to successor facts already computed by reaching
    definitions. This preserves read-before-write and loop-carried self-edges.
    """
    limits = limits or DefUseLimits()
    if method_ir.status != "analyzable" or method_ir.body is None:
        raise ValueError("def-use construction requires an eligible complete MethodIR")
    if cfg.method_id != method_ir.id or reaching_result.method_id != method_ir.id:
        raise ValueError("MethodIR, CFG and reaching-definitions identities do not match")
    validate_cfg(cfg, method=method_ir)
    if reaching_result.cfg_signature != _cfg_signature(cfg):
        raise ValueError("reaching-definitions result belongs to a different CFG")
    if (not reaching_result.converged
            or reaching_result.solver_result.direction is not AnalysisDirection.FORWARD
            or reaching_result.active_node_ids != tuple(sorted(cfg.reachable_node_ids))
            or reaching_result.unreachable_node_ids != tuple(sorted(cfg.unreachable_node_ids))):
        raise ValueError("def-use construction requires converged reaching definitions")

    all_uses: list[UseOccurrence] = []
    use_reaching: dict[UseId, tuple[DefinitionId, ...]] = {}
    unavailable: list[UseId] = []
    without_defs: list[UseId] = []
    diagnostics: list[Diagnostic] = []
    edges: list[DefUseEdge] = []
    reachable = set(cfg.reachable_node_ids)
    definitions_by_id = reaching_result.definitions_by_id

    for node in cfg.nodes:
        parts = _node_read_parts(node)
        is_reachable = node.id in reachable
        for occurrence_index, part in enumerate(parts):
            if len(all_uses) >= limits.max_use_occurrences_per_method:
                raise ResourceLimitError(
                    "def-use occurrence limit exceeded "
                    f"(max_use_occurrences_per_method={limits.max_use_occurrences_per_method})"
                )
            use_id = UseId(method_ir.id, len(all_uses))
            use = UseOccurrence(
                use_id, part.variable, node.id, part.span, node.span or method_ir.span,
                occurrence_index, part.context, part.operand_path,
                part.operator_path, is_reachable,
            )
            all_uses.append(use)
            if not is_reachable:
                unavailable.append(use_id)
                continue

            reaching_here = tuple(sorted(
                definition_id for definition_id in reaching_result.in_fact(node.id)
                if definitions_by_id[definition_id].variable == part.variable
            ))
            use_reaching[use_id] = reaching_here
            if not reaching_here:
                without_defs.append(use_id)
                diagnostics.append(Diagnostic(
                    "use_without_reaching_definition",
                    "No reaching definition was found for this local use; this is not a complete Java definite-assignment check.",
                    part.span,
                ))
            for definition_id in reaching_here:
                if len(edges) >= limits.max_edges_per_method:
                    raise ResourceLimitError(
                        "def-use edge limit exceeded "
                        f"(max_edges_per_method={limits.max_edges_per_method})"
                    )
                if definitions_by_id[definition_id].variable != use.variable:
                    raise ValueError("def-use edge endpoints have different VariableIds")
                edges.append(DefUseEdge(definition_id, use_id))

    uses_by_definition: dict[DefinitionId, list[UseId]] = {
        definition.id: [] for definition in reaching_result.definitions
    }
    for edge in edges:
        uses_by_definition[edge.definition_id].append(edge.use_id)
    reverse_index = MappingProxyType({
        definition_id: tuple(use_ids)
        for definition_id, use_ids in uses_by_definition.items()
    })
    forward_index = MappingProxyType(dict(use_reaching))
    return DefUseResult(
        method_ir.id, reaching_result.definitions, tuple(all_uses), tuple(edges),
        forward_index, reverse_index, tuple(without_defs), tuple(unavailable),
        tuple(diagnostics),
    )
