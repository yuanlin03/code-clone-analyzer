"""Backward live-variable analysis and write-occurrence liveness facts."""

from dataclasses import dataclass

from .cfg import CFGNode, ControlFlowGraph, validate_cfg
from .dataflow import (
    AbstractDomain, AnalysisDirection, DataflowLimits, DataflowProblem,
    DataflowResult, DataflowStats, solve_dataflow, validate_dataflow_result,
)
from .ir import Declaration, MethodIR, MethodId, SourceSpan, VariableId
from .reaching_definitions import _cfg_signature
from .resources import ResourceLimitError


@dataclass(frozen=True, slots=True)
class NodeUseDef:
    """Static USE/DEF sets and ordered variable writes for one CFG node."""

    node_id: int
    use: frozenset[VariableId]
    define: frozenset[VariableId]
    write_occurrence_count: int
    uninitialized_declaration: VariableId | None = None


@dataclass(frozen=True, slots=True)
class WriteLiveness:
    """Liveness of one written value immediately after its static write site."""

    variable: VariableId
    node_id: int
    write_occurrence_index: int
    span: SourceSpan
    reachable: bool
    value_live_after: bool | None

    @property
    def dead_value_candidate(self) -> bool:
        return self.reachable and self.value_live_after is False


@dataclass(frozen=True, slots=True)
class LivenessLimits:
    max_write_occurrences_per_method: int = 20_000
    dataflow: DataflowLimits = DataflowLimits()

    def __post_init__(self):
        value = self.max_write_occurrences_per_method
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise ValueError("max_write_occurrences_per_method must be a positive integer")


@dataclass(frozen=True, slots=True)
class LivenessResult:
    method_id: MethodId
    cfg_signature: tuple[object, ...]
    variable_universe: tuple[VariableId, ...]
    node_use_def: tuple[NodeUseDef, ...]
    solver_result: DataflowResult[frozenset[VariableId]]
    write_liveness: tuple[WriteLiveness, ...]
    diagnostics: tuple[object, ...] = ()

    @property
    def in_facts(self):
        return self.solver_result.in_facts

    @property
    def out_facts(self):
        return self.solver_result.out_facts

    @property
    def active_node_ids(self) -> tuple[int, ...]:
        return self.solver_result.active_node_ids

    @property
    def unreachable_node_ids(self) -> tuple[int, ...]:
        return self.solver_result.unreachable_node_ids

    @property
    def stats(self) -> DataflowStats:
        return self.solver_result.stats

    @property
    def converged(self) -> bool:
        return self.solver_result.converged

    @property
    def use_facts(self) -> tuple[frozenset[VariableId], ...]:
        return tuple(item.use for item in self.node_use_def)

    @property
    def def_facts(self) -> tuple[frozenset[VariableId], ...]:
        return tuple(item.define for item in self.node_use_def)

    @property
    def dead_value_candidates(self) -> tuple[WriteLiveness, ...]:
        return tuple(write for write in self.write_liveness if write.dead_value_candidate)

    @property
    def unavailable_write_occurrences(self) -> tuple[WriteLiveness, ...]:
        return tuple(write for write in self.write_liveness if not write.reachable)

    def in_fact(self, node_id: int) -> frozenset[VariableId]:
        return self.solver_result.in_fact(node_id)

    def out_fact(self, node_id: int) -> frozenset[VariableId]:
        return self.solver_result.out_fact(node_id)


def _node_use_def(node: CFGNode) -> NodeUseDef:
    """Build USE/DEF from this IR's read-before-write statement effects."""
    use: set[VariableId] = set()
    definitions: set[VariableId] = set()
    # Current structured statements expose their reads before their writes.
    # Keep the scan ordered so a future node with mixed effects can preserve
    # read-before-first-write semantics rather than filtering by final DEF.
    for read in node.effects.reads:
        if read.variable not in definitions:
            use.add(read.variable)
    for write in node.effects.writes:
        definitions.add(write.variable)
    uninitialized = None
    if isinstance(node.statement, Declaration) and node.statement.initializer is None:
        # Executing a fresh declaration invalidates any prior iteration's
        # value for this same local identity, but it is not an initialized
        # write occurrence and therefore cannot be a dead-value candidate.
        uninitialized = node.statement.variable
        definitions.add(uninitialized)
    return NodeUseDef(node.id, frozenset(use), frozenset(definitions),
                      len(node.effects.writes), uninitialized)


def analyze_liveness(
    method_ir: MethodIR,
    cfg: ControlFlowGraph,
    *,
    limits: LivenessLimits | None = None,
) -> LivenessResult:
    """Compute intraprocedural backward may-liveness and write-value facts."""
    limits = limits or LivenessLimits()
    if method_ir.status != "analyzable" or method_ir.body is None:
        raise ValueError("liveness requires an eligible complete MethodIR")
    if method_ir.id != cfg.method_id:
        raise ValueError("MethodIR and CFG method identities do not match")
    validate_cfg(cfg, method=method_ir)

    variable_universe = tuple(variable.id for variable in method_ir.variables)
    if set(variable_universe) != set(cfg.variable_ids):
        raise ValueError("CFG and MethodIR VariableId tables do not match")

    total_writes = sum(len(node.effects.writes) for node in cfg.nodes)
    if total_writes > limits.max_write_occurrences_per_method:
        raise ResourceLimitError(
            "liveness write-occurrence limit exceeded "
            "(max_write_occurrences_per_method="
            f"{limits.max_write_occurrences_per_method})"
        )

    node_facts = tuple(_node_use_def(node) for node in cfg.nodes)
    domain = AbstractDomain(
        frozenset(), lambda left, right: left | right,
        less_equal=lambda left, right: left <= right,
        fact_size=len,
    )

    def transfer(node: CFGNode, out_fact: frozenset[VariableId]) -> frozenset[VariableId]:
        facts = node_facts[node.id]
        return facts.use | (out_fact - facts.define)

    problem = DataflowProblem(
        AnalysisDirection.BACKWARD, domain, transfer, frozenset(),
    )
    solver_result = solve_dataflow(cfg, problem, limits=limits.dataflow)

    reachable = set(cfg.reachable_node_ids)
    write_liveness: list[WriteLiveness] = []
    for node in cfg.nodes:
        writes = node.effects.writes
        if not writes:
            continue
        if node.id not in reachable:
            write_liveness.extend(
                WriteLiveness(write.variable, node.id, index, write.span, False, None)
                for index, write in enumerate(writes)
            )
            continue
        live = set(solver_result.out_fact(node.id))
        live_after_replay: list[bool] = [False] * len(writes)
        # Writes execute in the order stored by Effects; walk them backwards
        # to recover liveness immediately after each individual write.
        for index in range(len(writes) - 1, -1, -1):
            write = writes[index]
            live_after_replay[index] = write.variable in live
            live.discard(write.variable)
        write_liveness.extend(
            WriteLiveness(write.variable, node.id, index, write.span, True,
                          live_after_replay[index])
            for index, write in enumerate(writes)
        )

    result = LivenessResult(
        method_ir.id, _cfg_signature(cfg), variable_universe, node_facts,
        solver_result, tuple(write_liveness), (),
    )
    if not validate_liveness_result(method_ir, cfg, result):
        raise ValueError("liveness solver result failed fixed-point validation")
    return result


def validate_liveness_result(method_ir: MethodIR, cfg: ControlFlowGraph,
                             result: LivenessResult) -> bool:
    """Check liveness identity, static USE/DEF facts, and solver equations."""
    try:
        validate_cfg(cfg, method=method_ir)
    except ValueError:
        return False
    if (method_ir.status != "analyzable" or method_ir.body is None
            or method_ir.id != cfg.method_id or result.method_id != method_ir.id
            or result.cfg_signature != _cfg_signature(cfg)
            or result.variable_universe != tuple(v.id for v in method_ir.variables)
            or len(result.node_use_def) != len(cfg.nodes)
            or tuple(item.node_id for item in result.node_use_def) != tuple(range(len(cfg.nodes)))):
        return False
    expected = tuple(_node_use_def(node) for node in cfg.nodes)
    if result.node_use_def != expected:
        return False
    domain = AbstractDomain(frozenset(), lambda left, right: left | right)
    facts = result.node_use_def
    problem = DataflowProblem(
        AnalysisDirection.BACKWARD, domain,
        lambda node, out: facts[node.id].use | (out - facts[node.id].define),
        frozenset(),
    )
    return validate_dataflow_result(cfg, problem, result.solver_result)
