"""Intraprocedural reaching-definitions may analysis for eligible method CFGs."""

from dataclasses import dataclass
from enum import Enum
from types import MappingProxyType
from typing import Mapping

from .cfg import CFGNode, ControlFlowGraph, validate_cfg
from .dataflow import (
    AbstractDomain, AnalysisDirection, DataflowLimits, DataflowProblem,
    DataflowResult, DataflowStats, solve_dataflow,
)
from .ir import (
    Assignment, Declaration, Diagnostic, MethodIR, MethodId, SourceSpan,
    Update, VariableId,
)
from .resources import ResourceLimitError


class DefinitionKind(str, Enum):
    PARAMETER = "parameter"
    INITIALIZED_DECLARATION = "initialized_declaration"
    ASSIGNMENT = "assignment"
    COMPOUND_ASSIGNMENT = "compound_assignment"
    INCREMENT_DECREMENT = "increment_decrement"


@dataclass(frozen=True, slots=True, order=True)
class DefinitionId:
    """Stable identity for one static write site within one method."""

    method_id: MethodId
    index: int


@dataclass(frozen=True, slots=True)
class Definition:
    id: DefinitionId
    variable: VariableId
    kind: DefinitionKind
    node_id: int
    span: SourceSpan
    statement_span: SourceSpan
    write_occurrence_index: int | None
    parameter_index: int | None


@dataclass(frozen=True, slots=True)
class NodeDefinitionTransfer:
    node_id: int
    gen: frozenset[DefinitionId]
    kill: frozenset[DefinitionId]
    ordered_write_definitions: tuple[DefinitionId, ...]
    uninitialized_kill_variables: tuple[VariableId, ...]


@dataclass(frozen=True, slots=True)
class ReachingDefinitionsLimits:
    max_definitions_per_method: int = 2_000
    dataflow: DataflowLimits = DataflowLimits()

    def __post_init__(self):
        if (isinstance(self.max_definitions_per_method, bool)
                or not isinstance(self.max_definitions_per_method, int)
                or self.max_definitions_per_method <= 0):
            raise ValueError("max_definitions_per_method must be a positive integer")


@dataclass(frozen=True, slots=True)
class ReachingDefinitionsResult:
    method_id: MethodId
    cfg_signature: tuple[object, ...]
    definitions: tuple[Definition, ...]
    definitions_by_variable: Mapping[VariableId, tuple[DefinitionId, ...]]
    definitions_by_id: Mapping[DefinitionId, Definition]
    node_transfers: tuple[NodeDefinitionTransfer, ...]
    solver_result: DataflowResult[frozenset[DefinitionId]]
    diagnostics: tuple[Diagnostic, ...]

    @property
    def in_facts(self):
        return self.solver_result.in_facts

    @property
    def out_facts(self):
        return self.solver_result.out_facts

    @property
    def active_node_ids(self):
        return self.solver_result.active_node_ids

    @property
    def unreachable_node_ids(self):
        return self.solver_result.unreachable_node_ids

    @property
    def stats(self) -> DataflowStats:
        return self.solver_result.stats

    @property
    def converged(self) -> bool:
        return self.solver_result.converged

    def in_fact(self, node_id: int) -> frozenset[DefinitionId]:
        return self.solver_result.in_fact(node_id)

    def out_fact(self, node_id: int) -> frozenset[DefinitionId]:
        return self.solver_result.out_fact(node_id)


def _cfg_signature(cfg: ControlFlowGraph) -> tuple[object, ...]:
    return (cfg.method_id, cfg.nodes, cfg.edges, cfg.reachable_node_ids,
            cfg.unreachable_node_ids, cfg.variable_ids)


def _definition_kind(node: CFGNode) -> DefinitionKind:
    statement = node.statement
    if isinstance(statement, Declaration) and statement.initializer is not None:
        return DefinitionKind.INITIALIZED_DECLARATION
    if isinstance(statement, Assignment):
        return (DefinitionKind.ASSIGNMENT if statement.operator == "="
                else DefinitionKind.COMPOUND_ASSIGNMENT)
    if isinstance(statement, Update):
        return DefinitionKind.INCREMENT_DECREMENT
    raise ValueError(f"CFG write at node {node.id} has no supported definition kind")


def analyze_reaching_definitions(
    method_ir: MethodIR,
    cfg: ControlFlowGraph,
    *,
    limits: ReachingDefinitionsLimits | None = None,
) -> ReachingDefinitionsResult:
    """Compute reaching definitions using the shared generic worklist solver.

    The universe includes all static supported write sites, including sites in
    graph-unreachable statements. Such a definition cannot propagate because
    the solver only evaluates entry-reachable nodes. An uninitialized local
    declaration kills definitions of that same VariableId without generating
    an initialized-value definition; this models a fresh declaration on a
    repeated loop iteration conservatively without implementing Java definite
    assignment.
    """
    limits = limits or ReachingDefinitionsLimits()
    if method_ir.status != "analyzable" or method_ir.body is None:
        raise ValueError("reaching definitions requires an eligible complete MethodIR")
    if cfg.method_id != method_ir.id:
        raise ValueError("MethodIR and CFG method identities do not match")
    validate_cfg(cfg, method=method_ir)

    definitions: list[Definition] = []

    def add_definition(variable: VariableId, kind: DefinitionKind, node_id: int,
                       span: SourceSpan, statement_span: SourceSpan,
                       occurrence_index: int | None,
                       parameter_index: int | None = None) -> DefinitionId:
        if len(definitions) >= limits.max_definitions_per_method:
            raise ResourceLimitError(
                "reaching-definition limit exceeded "
                f"(max_definitions_per_method={limits.max_definitions_per_method})"
            )
        ident = DefinitionId(method_ir.id, len(definitions))
        definitions.append(Definition(ident, variable, kind, node_id, span,
                                      statement_span, occurrence_index, parameter_index))
        return ident

    variable_by_id = {variable.id: variable for variable in method_ir.variables}
    if set(cfg.variable_ids) != set(variable_by_id):
        raise ValueError("CFG and MethodIR VariableId tables do not match")
    # Parameter definitions enter exactly once as the forward boundary fact.
    for parameter_index, variable_id in enumerate(method_ir.parameters):
        variable = variable_by_id[variable_id]
        add_definition(variable_id, DefinitionKind.PARAMETER, cfg.entry_id,
                       variable.span, method_ir.span, None, parameter_index)

    # Include every static write site in node/source order, reachable or not.
    write_definitions: dict[tuple[int, int], DefinitionId] = {}
    uninitialized_by_node: dict[int, tuple[VariableId, ...]] = {}
    for node in cfg.nodes:
        statement = node.statement
        if isinstance(statement, Declaration) and statement.initializer is None:
            uninitialized_by_node[node.id] = (statement.variable,)
        for write_index, occurrence in enumerate(node.effects.writes):
            write_definitions[(node.id, write_index)] = add_definition(
                occurrence.variable, _definition_kind(node), node.id,
                occurrence.span, node.span or method_ir.span, write_index,
            )

    by_variable_lists: dict[VariableId, list[DefinitionId]] = {
        variable.id: [] for variable in method_ir.variables
    }
    for definition in definitions:
        by_variable_lists[definition.variable].append(definition.id)
    by_variable = {
        variable_id: tuple(values)
        for variable_id, values in sorted(by_variable_lists.items())
    }
    all_by_variable = {key: frozenset(value) for key, value in by_variable.items()}

    # Parameter sites are boundary facts, not entry-node GEN operations.
    parameter_ids = frozenset(
        definition.id for definition in definitions
        if definition.kind is DefinitionKind.PARAMETER
    )
    node_transfers: list[NodeDefinitionTransfer] = []
    for node in cfg.nodes:
        gen: set[DefinitionId] = set()
        kill: set[DefinitionId] = set()
        writes = tuple(write_definitions[(node.id, index)]
                       for index in range(len(node.effects.writes)))
        uninitialized = uninitialized_by_node.get(node.id, ())
        # Replay definition events in order. This remains correct if a future
        # CFG node contains multiple writes to the same VariableId.
        events: list[tuple[str, DefinitionId | VariableId]] = [
            ("kill", variable_id) for variable_id in uninitialized
        ] + [("write", definition_id) for definition_id in writes]
        for event_kind, value in events:
            if event_kind == "kill":
                variable_id = value
                variable_definitions = all_by_variable[variable_id]
                gen.difference_update(variable_definitions)
                kill.update(variable_definitions)
            else:
                definition_id = value
                definition = definitions[definition_id.index]
                variable_definitions = all_by_variable[definition.variable]
                gen.difference_update(variable_definitions)
                gen.add(definition_id)
                kill.update(variable_definitions)
                kill.discard(definition_id)
        # The entry boundary alone introduces parameters.
        if node.id == cfg.entry_id:
            gen.difference_update(parameter_ids)
            kill.difference_update(parameter_ids)
        node_transfers.append(NodeDefinitionTransfer(
            node.id, frozenset(gen), frozenset(kill), writes, uninitialized,
        ))

    domain = AbstractDomain(
        frozenset(), lambda left, right: left | right,
        less_equal=lambda left, right: left <= right,
        fact_size=len,
    )
    boundary = parameter_ids
    transfer_by_node = tuple(node_transfers)

    def transfer(node: CFGNode, incoming: frozenset[DefinitionId]) -> frozenset[DefinitionId]:
        effects = transfer_by_node[node.id]
        return effects.gen | (incoming - effects.kill)

    problem = DataflowProblem(AnalysisDirection.FORWARD, domain, transfer, boundary)
    solver_result = solve_dataflow(cfg, problem, limits=limits.dataflow)
    index = MappingProxyType(dict(by_variable))
    definitions_index = MappingProxyType({definition.id: definition for definition in definitions})
    return ReachingDefinitionsResult(
        method_ir.id, _cfg_signature(cfg), tuple(definitions), index,
        definitions_index, tuple(node_transfers), solver_result, (),
    )
