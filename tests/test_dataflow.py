from dataclasses import dataclass
from dataclasses import replace

import pytest

from codeclone.binding import extract_methods
from codeclone.cfg import NodeKind, build_cfg
from codeclone.cfg import CFGEdge, CFGNode, EdgeKind
from codeclone.dataflow import (
    AbstractDomain, AnalysisDirection, DataflowLimits, DataflowProblem,
    solve_dataflow, validate_dataflow_result,
)
from codeclone.parser import parse_java
from codeclone.resources import ResourceLimitError


def graph(source):
    return build_cfg(extract_methods(parse_java(source), source)[0])


def powerset_domain():
    return AbstractDomain(frozenset(), lambda left, right: left | right,
                          less_equal=lambda left, right: left <= right,
                          fact_size=len)


def forward_sets(g, generated=None, *, boundary=frozenset(), limit=None):
    generated = generated or {}
    domain = powerset_domain()
    problem = DataflowProblem(
        AnalysisDirection.FORWARD, domain,
        lambda node, incoming: incoming | generated.get(node.id, frozenset()),
        boundary,
    )
    result = solve_dataflow(g, problem, limits=limit)
    return problem, result


def test_java_straight_line_forward_propagation_and_exact_facts():
    g = graph("class C { int f(int x) { int y=x; y=y+1; return y; } }")
    problem, result = forward_sets(g, {1: frozenset({"decl-y"}), 2: frozenset({"assign-y"})})
    assert [result.in_fact(i) for i in range(len(g.nodes))] == [
        frozenset(), frozenset(), frozenset({"decl-y"}),
        frozenset({"decl-y", "assign-y"}), frozenset({"decl-y", "assign-y"}),
    ]
    assert validate_dataflow_result(g, problem, result)


def test_empty_method_has_boundary_facts_at_entry_and_exit():
    g = graph("class C { void f() {} }")
    problem, result = forward_sets(g)
    assert g.nodes[g.entry_id].kind is NodeKind.ENTRY
    assert g.nodes[g.exit_id].kind is NodeKind.EXIT
    assert result.active_node_ids == (g.entry_id, 1, g.exit_id)
    assert all(result.in_fact(i) == frozenset() and result.out_fact(i) == frozenset()
               for i in result.active_node_ids)
    assert validate_dataflow_result(g, problem, result)


def test_forward_branch_merge_uses_all_predecessors_and_unreachable_is_unavailable():
    g = graph("class C { int f(boolean a) { int x=0; if(a) x=1; else x=2; return x; } }")
    assignments = [n.id for n in g.nodes if n.kind is NodeKind.ASSIGNMENT]
    init = next(n.id for n in g.nodes if n.kind is NodeKind.DECLARATION)
    ret = next(n.id for n in g.nodes if n.kind is NodeKind.RETURN)
    problem, result = forward_sets(g, {
        init: frozenset({"x0"}), assignments[0]: frozenset({"x1"}),
        assignments[1]: frozenset({"x2"}),
    })
    assert result.in_fact(ret) == frozenset({"x0", "x1", "x2"})
    assert len(g.predecessors[ret]) == 2
    assert validate_dataflow_result(g, problem, result)

    unreachable = graph("class C { void f() { return; int x=1; } }")
    p2, r2 = forward_sets(unreachable, {1: frozenset({"boundary-never"})})
    assert r2.unreachable_node_ids
    assert all(not r2.in_facts[n].available for n in r2.unreachable_node_ids)
    assert validate_dataflow_result(unreachable, p2, r2)


def test_forward_loop_carried_facts_and_nested_loop_reach_a_fixed_point():
    for source in [
        "class C { void f(int x) { while(x>0) x--; } }",
        "class C { void f(int x,int y) { while(x>0) { while(y>0) y--; x--; } } }",
    ]:
        g = graph(source)
        problem, result = forward_sets(g, {n.id: frozenset({f"seen-{n.id}"}) for n in g.nodes})
        assert result.stats.worklist_pops > len(result.active_node_ids)
        assert result.stats.propagated_fact_changes > len(g.nodes)
        assert validate_dataflow_result(g, problem, result)


def test_forward_self_loop_boundary_equal_to_bottom_still_processes_all_nodes():
    g = graph("class C { void f() { for(;;) { } } }")
    problem, result = forward_sets(g)
    assert result.in_fact(g.entry_id) == frozenset()
    assert result.stats.worklist_pops >= len(result.active_node_ids)
    assert validate_dataflow_result(g, problem, result)


def test_forward_nonbottom_boundary_and_entry_transfer_convention():
    g = graph("class C { void f() {} }")
    domain = powerset_domain()
    problem = DataflowProblem(AnalysisDirection.FORWARD, domain,
                              lambda node, fact: fact | ({"entry-transfer"} if node.id == 0 else set()),
                              frozenset({"boundary"}))
    result = solve_dataflow(g, problem)
    assert result.in_fact(0) == frozenset({"boundary"})
    assert result.out_fact(0) == frozenset({"boundary", "entry-transfer"})
    assert result.in_fact(1) == frozenset({"boundary", "entry-transfer"})
    assert validate_dataflow_result(g, problem, result)


def test_forward_stores_latest_in_when_out_does_not_change():
    g = graph("class C { void f(int x) { while(x>0) x--; } }")
    condition = next(n.id for n in g.nodes if n.kind is NodeKind.LOOP_CONDITION)
    update = next(n.id for n in g.nodes if n.kind is NodeKind.UPDATE)
    domain = powerset_domain()

    def transfer(node, fact):
        # The branch inputs differ, while this node's generated OUT is constant.
        if node.id == g.entry_id:
            return frozenset({"seed"})
        if node.id == condition:
            return frozenset({"constant-out"})
        if node.id == update:
            return fact | {"loop-input"}
        return fact

    problem = DataflowProblem(AnalysisDirection.FORWARD, domain, transfer, frozenset())
    result = solve_dataflow(g, problem)
    assert result.in_fact(condition) == frozenset({"seed", "constant-out", "loop-input"})
    assert result.out_fact(condition) == frozenset({"constant-out"})
    assert validate_dataflow_result(g, problem, result)


def test_backward_liveness_style_propagation_and_branch_merge():
    g = graph("class C { int f(int x,boolean a) { int y=x; if(a) y=2; return y; } }")
    domain = powerset_domain()
    # Test-only USE/DEF facts by node; transfer is USE union (OUT - DEF).
    uses = {1: frozenset({"x"}), 2: frozenset({"a"}), 3: frozenset({"y"}), 4: frozenset({"y"})}
    defs = {1: frozenset({"y"}), 3: frozenset({"y"})}
    problem = DataflowProblem(
        AnalysisDirection.BACKWARD, domain,
        lambda node, out: uses.get(node.id, frozenset()) | (out - defs.get(node.id, frozenset())),
        frozenset(),
    )
    result = solve_dataflow(g, problem)
    assert result.in_fact(g.entry_id) == frozenset({"x", "a"})
    assert result.in_fact(next(n.id for n in g.nodes if n.kind is NodeKind.RETURN)) == frozenset({"y"})
    assert validate_dataflow_result(g, problem, result)


def test_backward_loop_propagation_and_exit_boundary_equal_bottom():
    g = graph("class C { void f(int x) { while(x>0) x--; } }")
    domain = powerset_domain()
    condition = next(n.id for n in g.nodes if n.kind is NodeKind.LOOP_CONDITION)
    problem = DataflowProblem(
        AnalysisDirection.BACKWARD, domain,
        lambda node, out: out | ({"x"} if node.id == condition else frozenset()),
        frozenset(),
    )
    result = solve_dataflow(g, problem)
    assert result.in_fact(g.entry_id) == frozenset({"x"})
    assert result.stats.worklist_pops > len(result.active_node_ids)
    assert validate_dataflow_result(g, problem, result)


def test_backward_nonbottom_exit_boundary_and_exit_transfer_convention():
    g = graph("class C { void f() {} }")
    domain = powerset_domain()
    problem = DataflowProblem(AnalysisDirection.BACKWARD, domain,
                              lambda node, fact: fact | ({"exit-transfer"} if node.id == g.exit_id else set()),
                              frozenset({"boundary"}))
    result = solve_dataflow(g, problem)
    assert result.out_fact(g.exit_id) == frozenset({"boundary"})
    assert result.in_fact(g.exit_id) == frozenset({"boundary", "exit-transfer"})
    assert result.out_fact(g.entry_id) == frozenset({"boundary", "exit-transfer"})
    assert validate_dataflow_result(g, problem, result)


def test_backward_stores_latest_out_when_in_does_not_change():
    g = graph("class C { void f(int x) { while(x>0) x--; } }")
    domain = powerset_domain()
    condition = next(n.id for n in g.nodes if n.kind is NodeKind.LOOP_CONDITION)
    update = next(n.id for n in g.nodes if n.kind is NodeKind.UPDATE)
    problem = DataflowProblem(
        AnalysisDirection.BACKWARD, domain,
        lambda node, fact: (frozenset({"constant-in"}) if node.id == condition
                            else fact | ({"loop-out"} if node.id == update else frozenset())),
        frozenset(),
    )
    result = solve_dataflow(g, problem)
    assert result.out_fact(condition) == frozenset({"constant-in", "loop-out"})
    assert result.in_fact(condition) == frozenset({"constant-in"})
    assert validate_dataflow_result(g, problem, result)


def test_backward_infinite_loop_is_analyzed_even_when_exit_unreachable():
    g = graph("class C { void f() { for(;;) { } } }")
    domain = powerset_domain()
    problem = DataflowProblem(AnalysisDirection.BACKWARD, domain, lambda node, fact: fact,
                              frozenset({"exit-boundary"}))
    result = solve_dataflow(g, problem)
    assert g.exit_id in result.unreachable_node_ids
    assert all(result.in_facts[n].available for n in result.active_node_ids)
    assert all(result.in_fact(n) == frozenset() for n in result.active_node_ids)
    assert validate_dataflow_result(g, problem, result)


def test_unreachable_nodes_do_not_contaminate_reachable_facts():
    # The statement after the if is reachable on the false edge; use an extra
    # statement after an unconditional return as the unreachable poison node.
    g = graph("class C { void f(boolean a) { if(a) return; int x=1; return; } }")
    generated = {n.id: frozenset({"poison"}) for n in g.nodes if n.id in g.unreachable_node_ids}
    problem, result = forward_sets(g, generated)
    assert all("poison" not in result.in_fact(n) for n in result.active_node_ids)
    assert validate_dataflow_result(g, problem, result)


def test_unreachable_predecessor_into_reachable_exit_is_filtered_forward_and_backward():
    base = graph("class C { void f() {} }")
    unreachable_id = len(base.nodes)
    synthetic = replace(
        base,
        nodes=base.nodes + (CFGNode(unreachable_id, NodeKind.EMPTY, None),),
        edges=base.edges + (CFGEdge(unreachable_id, base.exit_id, EdgeKind.NORMAL),),
        unreachable_node_ids=(unreachable_id,),
    )
    domain = powerset_domain()
    forward_problem = DataflowProblem(
        AnalysisDirection.FORWARD, domain,
        lambda node, fact: fact | ({"unreachable-poison"} if node.id == unreachable_id else frozenset()),
        frozenset(),
    )
    forward = solve_dataflow(synthetic, forward_problem)
    assert not forward.in_facts[unreachable_id].available
    assert not forward.out_facts[unreachable_id].available
    assert "unreachable-poison" not in forward.in_fact(base.exit_id)
    assert validate_dataflow_result(synthetic, forward_problem, forward)

    backward_problem = DataflowProblem(
        AnalysisDirection.BACKWARD, domain,
        lambda node, fact: fact | ({"unreachable-poison"} if node.id == unreachable_id else frozenset()),
        frozenset({"exit-boundary"}),
    )
    backward = solve_dataflow(synthetic, backward_problem)
    assert not backward.in_facts[unreachable_id].available
    assert not backward.out_facts[unreachable_id].available
    assert "unreachable-poison" not in backward.in_fact(base.exit_id)
    assert "unreachable-poison" not in backward.out_fact(base.exit_id)
    assert validate_dataflow_result(synthetic, backward_problem, backward)


def test_results_are_deterministic_and_pending_work_is_deduplicated():
    g = graph("class C { void f(boolean a) { while(a) { if(a) a=false; } } }")
    _, first = forward_sets(g, {1: frozenset({"one"})})
    _, second = forward_sets(g, {1: frozenset({"one"})})
    assert first == second
    assert first.stats.enqueue_count < first.stats.worklist_pops + len(first.active_node_ids)
    assert first.stats.maximum_pending <= len(first.active_node_ids)


@dataclass(frozen=True)
class StructuredFact:
    names: frozenset[str]
    flag: bool


def test_nonset_immutable_structured_domain_is_supported():
    g = graph("class C { void f() {} }")
    bottom = StructuredFact(frozenset(), False)

    def join(left, right):
        return StructuredFact(left.names | right.names, left.flag or right.flag)

    domain = AbstractDomain(bottom, join,
                            less_equal=lambda left, right: left.names <= right.names and (not left.flag or right.flag))
    problem = DataflowProblem(AnalysisDirection.FORWARD, domain,
                              lambda node, fact: StructuredFact(fact.names | {str(node.id)}, fact.flag or node.id == 1),
                              bottom)
    result = solve_dataflow(g, problem)
    assert result.out_fact(g.exit_id) == StructuredFact(frozenset({"0", "1", "2"}), True)
    assert validate_dataflow_result(g, problem, result)


def test_finite_scalar_nonset_domain_is_supported():
    g = graph("class C { void f() {} }")
    domain = AbstractDomain(0, max, less_equal=lambda left, right: left <= right)
    problem = DataflowProblem(AnalysisDirection.FORWARD, domain,
                              lambda node, fact: min(2, fact + (1 if node.id == 1 else 0)), 0)
    result = solve_dataflow(g, problem)
    assert [result.out_fact(i) for i in range(len(g.nodes))] == [0, 1, 1]
    assert validate_dataflow_result(g, problem, result)


def test_round_robin_reference_matches_bottom_initialized_worklist():
    g = graph("class C { int f(int x) { while(x>0) x--; return x; } }")
    generated = {n.id: frozenset({str(n.id)}) for n in g.nodes if n.kind in {NodeKind.DECLARATION, NodeKind.UPDATE}}
    problem, result = forward_sets(g, generated)
    active = sorted(g.reachable_node_ids)
    ins = {n: frozenset() for n in active}
    outs = {n: frozenset() for n in active}
    pred = g.predecessors
    for _ in range(1000):
        changed = False
        for node_id in active:
            incoming = frozenset() if node_id == g.entry_id else frozenset().union(*(outs[p] for p in pred[node_id] if p in outs))
            outgoing = incoming | generated.get(node_id, frozenset())
            if incoming != ins[node_id] or outgoing != outs[node_id]:
                ins[node_id], outs[node_id] = incoming, outgoing
                changed = True
        if not changed:
            break
    else:
        pytest.fail("test-only round-robin solver did not converge")
    assert {n: result.in_fact(n) for n in active} == ins
    assert {n: result.out_fact(n) for n in active} == outs
    assert validate_dataflow_result(g, problem, result)


def test_resource_limit_raises_without_returning_partial_result():
    g = graph("class C { void f() { int x=1; x++; return; } }")
    with pytest.raises(ResourceLimitError, match="worklist operation"):
        solve_dataflow(g, DataflowProblem(AnalysisDirection.FORWARD, powerset_domain(), lambda n, f: f,
                                         frozenset()), limits=DataflowLimits(max_worklist_operations=1))


def test_optional_fact_size_limit_is_explicit():
    g = graph("class C { void f() { int x=1; } }")
    p = DataflowProblem(AnalysisDirection.FORWARD, powerset_domain(),
                        lambda node, fact: fact | ({"oversize", "extra"} if node.id == 0 else set()), frozenset())
    with pytest.raises(ResourceLimitError, match="fact size"):
        solve_dataflow(g, p, limits=DataflowLimits(max_fact_size=0 + 1))


def test_fact_size_limit_requires_a_domain_size_function():
    g = graph("class C { void f() {} }")
    domain = AbstractDomain(0, max)
    problem = DataflowProblem(AnalysisDirection.FORWARD, domain, lambda n, f: f, 0)
    with pytest.raises(ValueError, match="fact_size function"):
        solve_dataflow(g, problem, limits=DataflowLimits(max_fact_size=10))


@pytest.mark.parametrize("kwargs", [
    {"max_worklist_operations": 0}, {"max_worklist_operations": True},
    {"max_fact_size": 0}, {"max_fact_size": -1},
])
def test_invalid_limit_configuration_is_rejected(kwargs):
    with pytest.raises(ValueError):
        DataflowLimits(**kwargs)


def test_equation_validation_detects_corrupted_fact_snapshot():
    from dataclasses import replace

    g = graph("class C { void f() {} }")
    problem, result = forward_sets(g)
    bad_slots = list(result.out_facts)
    from codeclone.dataflow import FactSlot
    bad_slots[g.exit_id] = FactSlot(True, frozenset({"wrong"}))
    assert not validate_dataflow_result(g, problem, replace(result, out_facts=tuple(bad_slots)))
