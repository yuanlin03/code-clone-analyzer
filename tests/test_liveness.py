from dataclasses import replace

import pytest

from codeclone.binding import extract_methods
from codeclone.cfg import CFGEdge, CFGNode, EdgeKind, NodeKind, build_cfg
from codeclone.dataflow import validate_dataflow_result
from codeclone.dataflow import DataflowLimits
from codeclone.ir import Effects, ReadOccurrence
from codeclone.liveness import (
    LivenessLimits, analyze_liveness, validate_liveness_result,
)
from codeclone.parser import parse_java
from codeclone.resources import ResourceLimitError


def analyze(source):
    method = extract_methods(parse_java(source), source)[0]
    cfg = build_cfg(method)
    result = analyze_liveness(method, cfg)
    return method, cfg, result


def ids(method, *names):
    by_name = {v.name: v.id for v in method.variables}
    return frozenset(by_name[name] for name in names)


def kind_nodes(cfg, kind):
    return [n.id for n in cfg.nodes if n.kind is kind]


def test_empty_method_has_empty_facts_at_all_nodes():
    method, cfg, result = analyze("class C { void f() {} }")
    assert result.variable_universe == ()
    assert result.use_facts == (frozenset(),) * len(cfg.nodes)
    assert result.def_facts == (frozenset(),) * len(cfg.nodes)
    assert all(result.in_fact(n) == result.out_fact(n) == frozenset()
               for n in result.active_node_ids)
    assert result.write_liveness == ()


def test_parameter_live_on_entry_when_used_and_unused_parameter_stays_dead():
    method, cfg, result = analyze("class C { int f(int a,int unused) { return a; } }")
    a, unused = method.parameters
    assert result.in_fact(cfg.entry_id) == frozenset({a})
    assert unused not in result.in_fact(cfg.entry_id)
    assert result.out_fact(cfg.entry_id) == frozenset({a})
    assert all(w.variable not in method.parameters for w in result.write_liveness)


def test_straight_line_initialized_declarations_use_def_and_exact_facts():
    method, cfg, result = analyze(
        "class Example { int f(int a) { int x=a+1; int y=x*2; return y; } }")
    a, x, y = method.parameters[0], method.variables[1].id, method.variables[2].id
    assert [(n.id, n.kind) for n in cfg.nodes] == [
        (0, NodeKind.ENTRY), (1, NodeKind.DECLARATION),
        (2, NodeKind.DECLARATION), (3, NodeKind.RETURN), (4, NodeKind.EXIT),
    ]
    assert [(fact.use, fact.define) for fact in result.node_use_def] == [
        (frozenset(), frozenset()), (frozenset({a}), frozenset({x})),
        (frozenset({x}), frozenset({y})), (frozenset({y}), frozenset()),
        (frozenset(), frozenset()),
    ]
    assert [(result.in_fact(i), result.out_fact(i)) for i in range(5)] == [
        (frozenset({a}), frozenset({a})),
        (frozenset({a}), frozenset({x})),
        (frozenset({x}), frozenset({y})),
        (frozenset({y}), frozenset()),
        (frozenset(), frozenset()),
    ]
    assert [(w.variable, w.node_id, w.write_occurrence_index, w.value_live_after)
            for w in result.write_liveness] == [(x, 1, 0, True), (y, 2, 0, True)]
    assert validate_liveness_result(method, cfg, result)


def test_read_before_write_assignment_and_compound_update_use_old_values():
    method, cfg, result = analyze(
        "class C { int f(int y) { int x=1; x=x+1; x+=y; x++; return x; } }")
    x, y = method.variables[1].id, method.parameters[0]
    assignments = kind_nodes(cfg, NodeKind.ASSIGNMENT)
    updates = kind_nodes(cfg, NodeKind.UPDATE)
    assert result.node_use_def[assignments[0]].use == frozenset({x})
    assert result.node_use_def[assignments[0]].define == frozenset({x})
    assert result.node_use_def[assignments[1]].use == frozenset({x, y})
    assert result.node_use_def[assignments[1]].define == frozenset({x})
    assert result.node_use_def[updates[0]].use == frozenset({x})
    assert result.node_use_def[updates[0]].define == frozenset({x})
    assert result.in_fact(cfg.entry_id) == frozenset({y})


def test_repeated_reads_and_independent_variables_are_not_collapsed_in_ir():
    method, cfg, result = analyze("class C { int f(int x,int y) { int z=x+x; y=4; return z; } }")
    x, y, z = method.parameters[0], method.parameters[1], method.variables[2].id
    decl = kind_nodes(cfg, NodeKind.DECLARATION)[0]
    assert [read.variable for read in cfg.nodes[decl].effects.reads] == [x, x]
    assert result.node_use_def[decl].use == frozenset({x})
    assert result.node_use_def[decl].define == frozenset({z})
    assert result.in_fact(cfg.entry_id) == frozenset({x})
    assert y not in result.in_fact(cfg.entry_id)


def test_uninitialized_declaration_defines_for_liveness_but_has_no_write_candidate():
    method, cfg, result = analyze("class C { void f(int b) { while(b) { int x; x++; } } }")
    x = method.variables[1].id
    uninit = kind_nodes(cfg, NodeKind.UNINITIALIZED_DECLARATION)[0]
    update = kind_nodes(cfg, NodeKind.UPDATE)[0]
    assert result.node_use_def[uninit].use == frozenset()
    assert result.node_use_def[uninit].define == frozenset({x})
    assert result.node_use_def[uninit].write_occurrence_count == 0
    # The declaration kills the previous x value, but b remains live as the
    # loop condition is evaluated again.
    assert result.out_fact(uninit) == frozenset({method.parameters[0], x})
    assert result.in_fact(uninit) == frozenset({method.parameters[0]})
    assert result.in_fact(update) == frozenset({method.parameters[0], x})
    assert all(write.variable != x or write.node_id != uninit for write in result.write_liveness)
    # The loop-carried update value is killed by the fresh declaration.
    assert x not in result.in_fact(kind_nodes(cfg, NodeKind.LOOP_CONDITION)[0])


def test_if_without_else_and_if_else_branch_liveness_union():
    method, cfg, result = analyze("class C { int f(boolean b) { int x=0; if(b) x=1; return x; } }")
    b, x = method.parameters[0], method.variables[1].id
    condition = kind_nodes(cfg, NodeKind.CONDITION)[0]
    assert result.node_use_def[condition].use == frozenset({b})
    assert result.out_fact(condition) == frozenset({x})
    assert result.in_fact(condition) == frozenset({b, x})
    assert result.in_fact(cfg.entry_id) == frozenset({b})

    method2, cfg2, result2 = analyze(
        "class C { int f(boolean b) { int x=0; if(b) x=1; else x=2; return x; } }")
    b2, x2 = method2.parameters[0], method2.variables[1].id
    cond2 = kind_nodes(cfg2, NodeKind.CONDITION)[0]
    branches = kind_nodes(cfg2, NodeKind.ASSIGNMENT)
    assert all(result2.in_fact(n) == frozenset() for n in branches)
    assert result2.out_fact(cond2) == frozenset()
    assert result2.in_fact(cond2) == frozenset({b2})


def test_while_and_for_loop_liveness_reaches_fixed_point():
    method, cfg, result = analyze(
        "class C { int f(int n) { int x=0; while(x<n) x=x+1; return x; } }")
    n, x = method.parameters[0], method.variables[1].id
    loop = kind_nodes(cfg, NodeKind.LOOP_CONDITION)[0]
    assignment = kind_nodes(cfg, NodeKind.ASSIGNMENT)[0]
    ret = kind_nodes(cfg, NodeKind.RETURN)[0]
    assert result.node_use_def[loop].use == frozenset({x, n})
    assert result.node_use_def[assignment].use == frozenset({x})
    assert result.node_use_def[assignment].define == frozenset({x})
    assert result.in_fact(loop) == result.out_fact(loop) == frozenset({x, n})
    assert result.in_fact(assignment) == result.out_fact(assignment) == frozenset({x, n})
    assert result.in_fact(ret) == frozenset({x})
    assert result.in_fact(cfg.entry_id) == frozenset({n})
    assert result.stats.worklist_pops > len(result.active_node_ids)

    method2, cfg2, result2 = analyze(
        "class C { int f(int n) { int s=0; for(int i=0;i<n;i++) s+=i; return s; } }")
    n2, s, i = method2.parameters[0], method2.variables[1].id, method2.variables[2].id
    loop2 = kind_nodes(cfg2, NodeKind.LOOP_CONDITION)[0]
    assert result2.node_use_def[loop2].use == frozenset({i, n2})
    assert result2.in_fact(cfg2.entry_id) == frozenset({n2})
    assert result2.in_fact(kind_nodes(cfg2, NodeKind.ASSIGNMENT)[0]) == frozenset({s, i, n2})


def test_nested_loops_break_and_continue_preserve_liveness_edges():
    method, cfg, result = analyze(
        "class C { int f(int x,int y,boolean b) { while(x>0) { for(;y>0;y--) { if(b) continue; break; } x--; } return x; } }")
    x, y, b = method.parameters
    assert result.in_fact(cfg.entry_id) == frozenset({x, y, b})
    for node_id in kind_nodes(cfg, NodeKind.CONTINUE) + kind_nodes(cfg, NodeKind.BREAK):
        assert result.in_facts[node_id].available
    assert result.stats.worklist_pops > len(result.active_node_ids)


def test_short_circuit_operands_are_read_only_at_their_lowered_condition_nodes():
    method, cfg, result = analyze(
        "class C { int f(boolean a,boolean b) { if(a&&b) return 1; return 0; } }")
    a, b = method.parameters
    conds = kind_nodes(cfg, NodeKind.CONDITION)
    assert len(conds) == 2
    assert [result.node_use_def[n].use for n in conds] == [frozenset({a}), frozenset({b})]
    assert all(result.node_use_def[n].define == frozenset() for n in conds)
    assert result.in_fact(cfg.entry_id) == frozenset({a, b})


def test_early_return_and_entry_unreachable_statements_have_unavailable_facts():
    method, cfg, result = analyze("class C { int f(int x) { if(x>0) return x; return 0; int y=2; } }")
    unreachable = set(cfg.unreachable_node_ids)
    assert unreachable
    assert all(not result.in_facts[n].available and not result.out_facts[n].available
               for n in unreachable)
    assert all(result.write_liveness[i].reachable for i in range(len(result.write_liveness))
               if result.write_liveness[i].node_id not in unreachable)


def test_unreachable_predecessor_of_reachable_exit_is_excluded():
    method = extract_methods(parse_java("class C { void f(int p) {} }") , "class C { void f(int p) {} }")[0]
    cfg = build_cfg(method)
    unreachable_id = len(cfg.nodes)
    poison = CFGNode(unreachable_id, NodeKind.EMPTY, method.span,
                     effects=Effects(reads=(ReadOccurrence(method.parameters[0], method.variables[0].span),)))
    synthetic = replace(
        cfg, nodes=cfg.nodes + (poison,),
        edges=cfg.edges + (CFGEdge(unreachable_id, cfg.exit_id, EdgeKind.NORMAL),),
        unreachable_node_ids=(unreachable_id,),
    )
    result = analyze_liveness(method, synthetic)
    assert not result.in_facts[unreachable_id].available
    assert result.in_fact(cfg.exit_id) == result.out_fact(cfg.exit_id) == frozenset()
    assert method.parameters[0] not in result.in_fact(cfg.entry_id)
    assert validate_liveness_result(method, synthetic, result)


def test_entry_reachable_infinite_loop_is_analyzed_without_reachable_exit():
    method, cfg, result = analyze("class C { void f(int unused) { for(;;) { } } }")
    assert cfg.exit_id in result.unreachable_node_ids
    assert all(result.in_facts[n].available and result.out_facts[n].available
               for n in result.active_node_ids)
    assert not result.in_fact(cfg.entry_id)
    assert not result.in_facts[cfg.exit_id].available


def test_disjoint_same_spelled_locals_have_distinct_liveness_facts():
    method, cfg, result = analyze(
        "class C { int f(boolean b) { if(b) { int x=1; x++; } else { int x=2; x++; } return 0; } }")
    xs = [variable.id for variable in method.variables if variable.name == "x"]
    assert len(xs) == 2 and xs[0] != xs[1]
    updates = kind_nodes(cfg, NodeKind.UPDATE)
    assert [result.node_use_def[n].use for n in updates] == [frozenset({xs[0]}), frozenset({xs[1]})]
    assert [result.node_use_def[n].define for n in updates] == [frozenset({xs[0]}), frozenset({xs[1]})]


def test_dead_initialized_local_and_overwritten_assignment_are_value_candidates():
    method, cfg, result = analyze(
        "class C { int f(int a) { int x=a+1; int z=100; int y=x*2; return y; } }")
    a, x, z, y = method.parameters[0], *(v.id for v in method.variables[1:])
    dead = result.dead_value_candidates
    assert [(write.variable, write.node_id, write.write_occurrence_index)
            for write in dead] == [(z, kind_nodes(cfg, NodeKind.DECLARATION)[1], 0)]
    assert result.in_fact(cfg.entry_id) == frozenset({a})
    assert result.out_fact(kind_nodes(cfg, NodeKind.DECLARATION)[0]) == frozenset({x})
    assert result.out_fact(kind_nodes(cfg, NodeKind.DECLARATION)[2]) == frozenset({y})

    method2, cfg2, result2 = analyze(
        "class C { int f(int a) { int x=a+1; x=a+2; return x; } }")
    x2 = method2.variables[1].id
    x_writes = [w for w in result2.write_liveness if w.variable == x2]
    assert [w.value_live_after for w in x_writes] == [False, True]
    assert [w.dead_value_candidate for w in x_writes] == [True, False]


def test_dead_potentially_throwing_definition_is_not_marked_safe_to_remove():
    method, cfg, result = analyze("class C { int f(int a) { int z=10/a; return a; } }")
    z = next(v.id for v in method.variables if v.name == "z")
    candidate = next(w for w in result.dead_value_candidates if w.variable == z)
    assert candidate.value_live_after is False
    assert not hasattr(candidate, "safe_to_remove")
    assert result.node_use_def[candidate.node_id].use == frozenset({method.parameters[0]})


def test_multiple_ordered_writes_get_occurrence_level_liveness():
    source = "class C { void f() { int x=0; return; } }"
    method = extract_methods(parse_java(source), source)[0]
    cfg = build_cfg(method)
    declaration = kind_nodes(cfg, NodeKind.DECLARATION)[0]
    return_node = kind_nodes(cfg, NodeKind.RETURN)[0]
    x = method.variables[0].id
    original_write = cfg.nodes[declaration].effects.writes[0]
    writes_node = replace(cfg.nodes[declaration], effects=Effects(writes=(original_write, original_write)))
    return_occurrence = ReadOccurrence(x, original_write.span)
    read_node = replace(cfg.nodes[return_node], effects=Effects(reads=(return_occurrence,)))
    nodes = tuple(writes_node if n.id == declaration else read_node if n.id == return_node else n
                  for n in cfg.nodes)
    synthetic = replace(cfg, nodes=nodes)
    result = analyze_liveness(method, synthetic)
    writes = [w for w in result.write_liveness if w.node_id == declaration]
    assert [w.write_occurrence_index for w in writes] == [0, 1]
    assert [w.value_live_after for w in writes] == [False, True]
    assert result.out_fact(declaration) == frozenset({x})


def test_deterministic_results_and_equation_validation():
    source = "class C { int f(int x) { while(x>0) x--; return x; } }"
    method = extract_methods(parse_java(source), source)[0]
    cfg = build_cfg(method)
    first, second = analyze_liveness(method, cfg), analyze_liveness(method, cfg)
    assert first == second
    assert validate_liveness_result(method, cfg, first)
    assert validate_dataflow_result(cfg, _problem(first), first.solver_result)


def _problem(result):
    from codeclone.dataflow import AbstractDomain, AnalysisDirection, DataflowProblem
    domain = AbstractDomain(frozenset(), lambda left, right: left | right)
    facts = result.node_use_def
    return DataflowProblem(
        AnalysisDirection.BACKWARD, domain,
        lambda node, out: facts[node.id].use | (out - facts[node.id].define),
        frozenset(),
    )


def test_resource_limits_and_invalid_configuration_are_explicit():
    source = "class C { void f() { int x=0; x++; } }"
    method = extract_methods(parse_java(source), source)[0]
    cfg = build_cfg(method)
    with pytest.raises(ResourceLimitError, match="write-occurrence limit"):
        analyze_liveness(method, cfg, limits=LivenessLimits(max_write_occurrences_per_method=1))
    with pytest.raises(ResourceLimitError, match="worklist operation"):
        analyze_liveness(method, cfg,
                         limits=LivenessLimits(dataflow=DataflowLimits(max_worklist_operations=1)))
    with pytest.raises(ValueError):
        LivenessLimits(max_write_occurrences_per_method=0)
