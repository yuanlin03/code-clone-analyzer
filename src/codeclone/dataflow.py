"""Generic deterministic worklist solver over the project's statement CFGs.

Abstract values supplied to this module must be immutable (or persistent), and
``join`` and ``transfer`` must be pure. The solver detects change using the
domain's semantic equality operation; it cannot prove lattice or monotonicity
contracts for arbitrary user-supplied functions.
"""

from collections import deque
from dataclasses import dataclass
from enum import Enum
from typing import Callable, Generic, TypeVar, cast

from .cfg import CFGNode, ControlFlowGraph, validate_cfg
from .ir import MethodId
from .resources import ResourceLimitError


Fact = TypeVar("Fact")


class AnalysisDirection(str, Enum):
    FORWARD = "forward"
    BACKWARD = "backward"


@dataclass(frozen=True, slots=True)
class AbstractDomain(Generic[Fact]):
    """Operations for a bottomed join-semilattice of immutable facts.

    ``less_equal`` is optional and is exposed for domain checks/tests; solving
    uses semantic equality and does not infer the order from joins.
    """

    bottom: Fact
    join: Callable[[Fact, Fact], Fact]
    equal: Callable[[Fact, Fact], bool] = lambda left, right: left == right
    less_equal: Callable[[Fact, Fact], bool] | None = None
    fact_size: Callable[[Fact], int] | None = None


@dataclass(frozen=True, slots=True)
class DataflowProblem(Generic[Fact]):
    direction: AnalysisDirection
    domain: AbstractDomain[Fact]
    transfer: Callable[[CFGNode, Fact], Fact]
    boundary: Fact


@dataclass(frozen=True, slots=True)
class DataflowLimits:
    max_worklist_operations: int = 100_000
    max_fact_size: int | None = None

    def __post_init__(self):
        if (isinstance(self.max_worklist_operations, bool)
                or not isinstance(self.max_worklist_operations, int)
                or self.max_worklist_operations <= 0):
            raise ValueError("max_worklist_operations must be a positive integer")
        if self.max_fact_size is not None and (
                isinstance(self.max_fact_size, bool)
                or not isinstance(self.max_fact_size, int)
                or self.max_fact_size <= 0):
            raise ValueError("max_fact_size must be a positive integer when provided")


@dataclass(frozen=True, slots=True)
class FactSlot(Generic[Fact]):
    """A node fact, or an explicit unavailable marker for unreachable nodes."""

    available: bool
    value: Fact | None = None


@dataclass(frozen=True, slots=True)
class DataflowStats:
    # A worklist operation is one dequeued node whose equations are evaluated.
    worklist_pops: int
    transfer_evaluations: int
    propagated_fact_changes: int
    binary_joins: int
    enqueue_count: int
    maximum_pending: int


@dataclass(frozen=True, slots=True)
class DataflowResult(Generic[Fact]):
    method_id: MethodId
    direction: AnalysisDirection
    in_facts: tuple[FactSlot[Fact], ...]
    out_facts: tuple[FactSlot[Fact], ...]
    active_node_ids: tuple[int, ...]
    unreachable_node_ids: tuple[int, ...]
    converged: bool
    stats: DataflowStats

    def in_fact(self, node_id: int) -> Fact:
        slot = self.in_facts[node_id]
        if not slot.available:
            raise ValueError(f"IN fact is unavailable for unreachable node {node_id}")
        return cast(Fact, slot.value)

    def out_fact(self, node_id: int) -> Fact:
        slot = self.out_facts[node_id]
        if not slot.available:
            raise ValueError(f"OUT fact is unavailable for unreachable node {node_id}")
        return cast(Fact, slot.value)


def _check_fact(problem: DataflowProblem[Fact], fact: Fact, limits: DataflowLimits) -> None:
    size = problem.domain.fact_size
    if limits.max_fact_size is not None and size is not None:
        measured = size(fact)
        if isinstance(measured, bool) or not isinstance(measured, int) or measured < 0:
            raise ValueError("domain fact_size must return a non-negative integer")
        if measured > limits.max_fact_size:
            raise ResourceLimitError(
                f"abstract fact size limit exceeded (max_fact_size={limits.max_fact_size})"
            )


def _join_facts(values: tuple[Fact, ...], problem: DataflowProblem[Fact],
                limits: DataflowLimits) -> Fact:
    result = problem.domain.bottom
    for value in values:
        result = problem.domain.join(result, value)
        _check_fact(problem, result, limits)
    return result


def solve_dataflow(cfg: ControlFlowGraph, problem: DataflowProblem[Fact], *,
                   limits: DataflowLimits | None = None) -> DataflowResult[Fact]:
    """Compute a fixed point for reachable CFG nodes or raise on resource limits.

    All entry-reachable nodes are initially scheduled in node-ID order. The
    entry (forward) or exit (backward) receives the boundary fact as its IN or
    OUT respectively, then its ordinary node transfer is applied exactly once
    per evaluation. Unreachable slots remain unavailable.
    """
    limits = limits or DataflowLimits()
    validate_cfg(cfg)
    if not isinstance(problem.direction, AnalysisDirection):
        raise ValueError("direction must be an AnalysisDirection")
    if limits.max_fact_size is not None and problem.domain.fact_size is None:
        raise ValueError("max_fact_size requires a domain fact_size function")

    active = tuple(sorted(cfg.reachable_node_ids))
    active_set = set(active)
    in_values: list[Fact | None] = [None] * len(cfg.nodes)
    out_values: list[Fact | None] = [None] * len(cfg.nodes)
    present = [False] * len(cfg.nodes)
    for node_id in active:
        in_values[node_id] = problem.domain.bottom
        out_values[node_id] = problem.domain.bottom
        present[node_id] = True

    predecessors, successors = cfg.predecessors, cfg.successors
    queue = deque(active)
    pending = set(active)
    enqueue_count = len(active)
    maximum_pending = len(queue)
    pops = transfers = changes = joins = 0

    def enqueue(node_ids: tuple[int, ...]) -> None:
        nonlocal enqueue_count, maximum_pending
        for candidate in node_ids:
            if candidate in active_set and candidate not in pending:
                queue.append(candidate)
                pending.add(candidate)
                enqueue_count += 1
        maximum_pending = max(maximum_pending, len(queue))

    while queue:
        if pops >= limits.max_worklist_operations:
            raise ResourceLimitError(
                "data-flow worklist operation limit exceeded "
                f"(max_worklist_operations={limits.max_worklist_operations})"
            )
        node_id = queue.popleft()
        pending.remove(node_id)
        pops += 1
        node = cfg.nodes[node_id]

        if problem.direction is AnalysisDirection.FORWARD:
            if node_id == cfg.entry_id:
                incoming = problem.boundary
            else:
                pred_facts = tuple(cast(Fact, out_values[p])
                                   for p in predecessors[node_id] if p in active_set)
                incoming = _join_facts(pred_facts, problem, limits)
                joins += len(pred_facts)
            _check_fact(problem, incoming, limits)
            in_values[node_id] = incoming
            outgoing = problem.transfer(node, incoming)
            transfers += 1
            _check_fact(problem, outgoing, limits)
            old = cast(Fact, out_values[node_id])
            if not problem.domain.equal(old, outgoing):
                out_values[node_id] = outgoing
                changes += 1
                enqueue(successors[node_id])
            else:
                out_values[node_id] = outgoing
        else:
            if node_id == cfg.exit_id:
                outgoing = problem.boundary
            else:
                succ_facts = tuple(cast(Fact, in_values[s])
                                   for s in successors[node_id] if s in active_set)
                outgoing = _join_facts(succ_facts, problem, limits)
                joins += len(succ_facts)
            _check_fact(problem, outgoing, limits)
            out_values[node_id] = outgoing
            incoming = problem.transfer(node, outgoing)
            transfers += 1
            _check_fact(problem, incoming, limits)
            old = cast(Fact, in_values[node_id])
            if not problem.domain.equal(old, incoming):
                in_values[node_id] = incoming
                changes += 1
                enqueue(predecessors[node_id])
            else:
                in_values[node_id] = incoming

    # `present` is retained separately from values so a legitimate None fact is safe.
    in_slots = tuple(FactSlot(present[i], in_values[i]) for i in range(len(cfg.nodes)))
    out_slots = tuple(FactSlot(present[i], out_values[i]) for i in range(len(cfg.nodes)))
    return DataflowResult(
        cfg.method_id, problem.direction, in_slots, out_slots, active,
        tuple(sorted(cfg.unreachable_node_ids)), True,
        DataflowStats(pops, transfers, changes, joins, enqueue_count, maximum_pending),
    )


def validate_dataflow_result(cfg: ControlFlowGraph, problem: DataflowProblem[Fact],
                             result: DataflowResult[Fact]) -> bool:
    """Independently check availability and every final data-flow equation.

    This checks fixed-point equation satisfaction, not leastness. Leastness
    additionally depends on bottom initialization and the domain/transfer
    contracts stated in the module documentation.
    """
    validate_cfg(cfg)
    if not result.converged or result.method_id != cfg.method_id:
        return False
    if result.direction is not problem.direction:
        return False
    active = tuple(sorted(cfg.reachable_node_ids))
    if result.active_node_ids != active:
        return False
    if result.unreachable_node_ids != tuple(sorted(cfg.unreachable_node_ids)):
        return False
    if len(result.in_facts) != len(cfg.nodes) or len(result.out_facts) != len(cfg.nodes):
        return False
    active_set = set(active)
    for node_id in range(len(cfg.nodes)):
        should_exist = node_id in active_set
        if result.in_facts[node_id].available != should_exist:
            return False
        if result.out_facts[node_id].available != should_exist:
            return False

    pred, succ = cfg.predecessors, cfg.successors
    for node_id in active:
        node = cfg.nodes[node_id]
        in_fact, out_fact = result.in_fact(node_id), result.out_fact(node_id)
        if problem.direction is AnalysisDirection.FORWARD:
            if node_id == cfg.entry_id:
                if not problem.domain.equal(in_fact, problem.boundary):
                    return False
            else:
                joined = _join_facts(tuple(result.out_fact(p) for p in pred[node_id]
                                           if p in active_set), problem, DataflowLimits())
                if not problem.domain.equal(in_fact, joined):
                    return False
            if not problem.domain.equal(out_fact, problem.transfer(node, in_fact)):
                return False
        else:
            if node_id == cfg.exit_id:
                if not problem.domain.equal(out_fact, problem.boundary):
                    return False
            else:
                joined = _join_facts(tuple(result.in_fact(s) for s in succ[node_id]
                                           if s in active_set), problem, DataflowLimits())
                if not problem.domain.equal(out_fact, joined):
                    return False
            if not problem.domain.equal(in_fact, problem.transfer(node, out_fact)):
                return False
    return True
