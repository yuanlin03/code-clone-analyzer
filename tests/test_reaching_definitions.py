from dataclasses import replace

import pytest

from codeclone.binding import extract_methods
from codeclone.cfg import build_cfg
from codeclone.dataflow import validate_dataflow_result
from codeclone.ir import Effects, WriteOccurrence
from codeclone.parser import parse_java
from codeclone.reaching_definitions import (
    DefinitionKind, ReachingDefinitionsLimits, analyze_reaching_definitions,
)
from codeclone.resources import ResourceLimitError


def setup(source, method_index=0, *, limits=None):
    methods = extract_methods(parse_java(source), source)
    method = methods[method_index]
    cfg = build_cfg(method)
    result = analyze_reaching_definitions(method, cfg, limits=limits)
    return method, cfg, result


def definition(result, *, variable=None, kind=None, node=None):
    found = [d for d in result.definitions
             if (variable is None or d.variable == variable)
             and (kind is None or d.kind is kind)
             and (node is None or d.node_id == node)]
    assert len(found) == 1
    return found[0].id


def test_parameter_definitions_are_boundary_facts_exactly_once():
    _, cfg, result = setup("class C { int f(int a, boolean b) { return a; } }")
    params = [d for d in result.definitions if d.kind is DefinitionKind.PARAMETER]
    assert [d.variable.index for d in params] == [0, 1]
    assert result.in_fact(cfg.entry_id) == frozenset(d.id for d in params)
    assert result.out_fact(cfg.entry_id) == frozenset(d.id for d in params)
    assert result.node_transfers[cfg.entry_id].gen == frozenset()
    assert result.node_transfers[cfg.entry_id].kill == frozenset()
    ret = next(n.id for n in cfg.nodes if n.kind.value == "return")
    assert result.in_fact(ret) == frozenset(d.id for d in params)
    assert validate_dataflow_result(cfg, _problem(result), result.solver_result)


def _problem(result):
    # The production wrapper's solver result is checked through its immutable
    # result data in the other tests; this helper rebuilds the exact transfer.
    from codeclone.dataflow import AbstractDomain, AnalysisDirection, DataflowProblem
    domain = AbstractDomain(frozenset(), lambda a, b: a | b)
    transfers = result.node_transfers
    return DataflowProblem(
        AnalysisDirection.FORWARD, domain,
        lambda node, incoming: transfers[node.id].gen | (incoming - transfers[node.id].kill),
        frozenset(d.id for d in result.definitions if d.kind is DefinitionKind.PARAMETER),
    )


def test_initialized_and_uninitialized_declarations_have_distinct_definition_semantics():
    _, cfg, result = setup("class C { int f() { int x; x=3; return x; } }")
    uninitialized = next(n for n in cfg.nodes if n.kind.value == "uninitialized_declaration")
    assert result.node_transfers[uninitialized.id].gen == frozenset()
    assignment = definition(result, variable=cfg.variable_ids[0], kind=DefinitionKind.ASSIGNMENT)
    assert result.node_transfers[uninitialized.id].kill == frozenset({assignment})
    assert not any(d.node_id == uninitialized.id for d in result.definitions)
    initialized = assignment
    assert result.in_fact(uninitialized.id) == frozenset()
    assert result.out_fact(uninitialized.id) == frozenset()
    assert any(d.id == initialized for d in result.definitions)
    assignment_node = next(d.node_id for d in result.definitions if d.id == initialized)
    assert result.out_fact(assignment_node) == frozenset({initialized})


def test_straight_line_assignment_kills_old_definition_and_preserves_other_variables():
    _, cfg, result = setup("class C { int f(int p) { int x=1; int y=2; x=3; return x+y; } }")
    x, y = cfg.variable_ids[1], cfg.variable_ids[2]
    x_decl = definition(result, variable=x, kind=DefinitionKind.INITIALIZED_DECLARATION)
    x_assign = definition(result, variable=x, kind=DefinitionKind.ASSIGNMENT)
    y_decl = definition(result, variable=y, kind=DefinitionKind.INITIALIZED_DECLARATION)
    ret = next(n.id for n in cfg.nodes if n.kind.value == "return")
    assert result.in_fact(ret) == frozenset({
        definition(result, variable=cfg.variable_ids[0], kind=DefinitionKind.PARAMETER),
        x_assign, y_decl,
    })
    assert x_decl not in result.in_fact(ret)


def test_if_without_else_merges_initial_and_branch_definition():
    _, cfg, result = setup("class C { int f(boolean b) { int x=0; if(b) x=1; return x; } }")
    x = cfg.variable_ids[1]
    initial = definition(result, variable=x, kind=DefinitionKind.INITIALIZED_DECLARATION)
    branch = definition(result, variable=x, kind=DefinitionKind.ASSIGNMENT)
    ret = next(n.id for n in cfg.nodes if n.kind.value == "return")
    parameter = definition(result, variable=cfg.variable_ids[0], kind=DefinitionKind.PARAMETER)
    assert result.in_fact(ret) == frozenset({parameter, initial, branch})


def test_if_else_and_both_branches_kill_the_initial_definition():
    _, cfg, result = setup("class C { int f(boolean b) { int x=0; if(b) x=1; else x=2; return x; } }")
    x = cfg.variable_ids[1]
    initial = definition(result, variable=x, kind=DefinitionKind.INITIALIZED_DECLARATION)
    branches = {d.id for d in result.definitions if d.variable == x and d.kind is DefinitionKind.ASSIGNMENT}
    ret = next(n.id for n in cfg.nodes if n.kind.value == "return")
    assert len(branches) == 2
    assert result.in_fact(ret) == frozenset(branches | {
        definition(result, variable=cfg.variable_ids[0], kind=DefinitionKind.PARAMETER),
    })
    assert initial not in result.in_fact(ret)


def test_while_loop_and_loop_carried_definitions_reach_condition_body_and_exit():
    _, cfg, result = setup("class C { int f(int n) { int x=0; while(x<n) x=x+1; return x; } }")
    x = cfg.variable_ids[1]
    init = definition(result, variable=x, kind=DefinitionKind.INITIALIZED_DECLARATION)
    assignment = definition(result, variable=x, kind=DefinitionKind.ASSIGNMENT)
    condition = next(n.id for n in cfg.nodes if n.kind.value == "loop_condition")
    ret = next(n.id for n in cfg.nodes if n.kind.value == "return")
    parameter = definition(result, variable=cfg.variable_ids[0], kind=DefinitionKind.PARAMETER)
    assert result.in_fact(condition) == frozenset({parameter, init, assignment})
    assert result.in_fact(ret) == frozenset({parameter, init, assignment})


def test_for_loop_and_nested_loop_convergence_keep_static_write_sites():
    _, cfg, result = setup("class C { int f(int n) { int s=0; for(int i=0;i<n;i++) { s+=i; } return s; } }")
    s, i = cfg.variable_ids[1], cfg.variable_ids[2]
    s_init = definition(result, variable=s, kind=DefinitionKind.INITIALIZED_DECLARATION)
    s_compound = definition(result, variable=s, kind=DefinitionKind.COMPOUND_ASSIGNMENT)
    i_init = definition(result, variable=i, kind=DefinitionKind.INITIALIZED_DECLARATION)
    i_update = definition(result, variable=i, kind=DefinitionKind.INCREMENT_DECREMENT)
    for_condition = next(n.id for n in cfg.nodes if n.kind.value == "loop_condition")
    assert {i_init, i_update}.issubset(result.in_fact(for_condition))
    assert len([d for d in result.definitions if d.variable == s and d.kind is DefinitionKind.COMPOUND_ASSIGNMENT]) == 1
    ret = next(n.id for n in cfg.nodes if n.kind.value == "return")
    expected = {
        definition(result, variable=cfg.variable_ids[0], kind=DefinitionKind.PARAMETER),
        s_init, s_compound, i_init, i_update,
    }
    assert result.in_fact(for_condition) == frozenset(expected)
    assert result.in_fact(ret) == frozenset(expected)

    _, nested_cfg, nested = setup("class C { void f(int x,int y) { while(x>0) { while(y>0) y--; x--; } } }")
    assert nested.converged
    assert nested.stats.worklist_pops > len(nested.active_node_ids)
    assert len([d for d in nested.definitions if d.kind is DefinitionKind.INCREMENT_DECREMENT]) == 2
    outer_x = nested_cfg.variable_ids[0]
    x_sites = {d.id for d in nested.definitions
               if d.variable == outer_x and d.kind is DefinitionKind.INCREMENT_DECREMENT}
    outer_condition = next(n.id for n in nested_cfg.nodes
                           if n.kind.value == "loop_condition")
    assert x_sites.issubset(nested.in_fact(outer_condition))


def test_compound_assignment_and_increment_each_have_one_static_definition():
    _, cfg, result = setup("class C { int f(int x,int y) { x+=y; x++; --x; return x; } }")
    kinds = [d.kind for d in result.definitions if d.variable == cfg.variable_ids[0]]
    assert kinds == [DefinitionKind.PARAMETER, DefinitionKind.COMPOUND_ASSIGNMENT,
                     DefinitionKind.INCREMENT_DECREMENT, DefinitionKind.INCREMENT_DECREMENT]
    ret = next(n.id for n in cfg.nodes if n.kind.value == "return")
    last_update = max(
        (d for d in result.definitions
         if d.variable == cfg.variable_ids[0] and d.kind is DefinitionKind.INCREMENT_DECREMENT),
        key=lambda d: d.id.index,
    )
    y_parameter = definition(result, variable=cfg.variable_ids[1], kind=DefinitionKind.PARAMETER)
    assert result.in_fact(ret) == frozenset({last_update.id, y_parameter})


def test_disjoint_same_spelling_variables_keep_separate_definition_sets():
    method, cfg, result = setup("class C { int f(boolean b) { if(b) { int x=1; x++; } else { int x=2; x++; } return 0; } }")
    local_ids = [v.id for v in method.variables if v.name == "x"]
    assert len(local_ids) == 2 and local_ids[0] != local_ids[1]
    defs = [d for d in result.definitions if d.variable in local_ids]
    assert {d.variable for d in defs} == set(local_ids)
    assert all(result.definitions_by_variable[var] for var in local_ids)
def test_unreachable_definition_is_in_universe_but_never_propagates():
    _, cfg, result = setup("class C { int f() { return 0; int x=2; } }")
    unreachable_decl = next(n.id for n in cfg.nodes if n.kind.value == "initialized_declaration")
    unreachable_def = definition(result, kind=DefinitionKind.INITIALIZED_DECLARATION)
    assert unreachable_def in result.definitions_by_id
    assert unreachable_decl in result.unreachable_node_ids
    assert not result.in_facts[unreachable_decl].available
    assert not result.out_facts[unreachable_decl].available
    assert unreachable_def not in result.in_fact(cfg.exit_id)


def test_entry_reachable_infinite_loop_is_analyzed_and_exit_can_remain_unreachable():
    _, cfg, result = setup("class C { void f() { int x=0; for(;;) { x++; } } }")
    x_defs = [d for d in result.definitions if d.variable == cfg.variable_ids[0]]
    assert len(x_defs) == 2
    assert cfg.exit_id in result.unreachable_node_ids
    assert result.solver_result.in_facts[cfg.exit_id].available is False
    assert result.converged


def test_uninitialized_declaration_in_loop_kills_prior_iteration_value():
    # Grammar-valid but Java-semantic-invalid due use before definite assignment.
    _, cfg, result = setup("class C { void f(boolean b) { while(b) { int x; x++; } } }")
    uninit = next(n.id for n in cfg.nodes if n.kind.value == "uninitialized_declaration")
    update = next(n.id for n in cfg.nodes if n.kind.value == "update")
    x = cfg.variable_ids[1]
    update_def = definition(result, variable=x, kind=DefinitionKind.INCREMENT_DECREMENT)
    assert result.node_transfers[uninit].kill == frozenset({update_def})
    bool_parameter = definition(result, variable=cfg.variable_ids[0], kind=DefinitionKind.PARAMETER)
    assert result.in_fact(update) == frozenset({bool_parameter})


def test_multiple_ordered_writes_in_one_synthetic_node_keep_only_last_gen():
    source = "class C { void f() { int x=0; } }"
    method = extract_methods(parse_java(source), source)[0]
    cfg = build_cfg(method)
    node = next(n for n in cfg.nodes if n.kind.value == "initialized_declaration")
    write = node.effects.writes[0]
    nodes = tuple(replace(n, effects=Effects(n.effects.reads, (write, write))) if n.id == node.id else n
                  for n in cfg.nodes)
    synthetic = replace(cfg, nodes=nodes)
    result = analyze_reaching_definitions(method, synthetic)
    ids = result.node_transfers[node.id].ordered_write_definitions
    assert len(ids) == 2 and ids[0] != ids[1]
    assert result.node_transfers[node.id].gen == frozenset({ids[1]})
    assert result.node_transfers[node.id].kill == frozenset({ids[0]})


def test_limits_identity_validation_and_deterministic_results():
    source = "class C { void f() { int x=1; x++; } }"
    method = extract_methods(parse_java(source), source)[0]
    cfg = build_cfg(method)
    first = analyze_reaching_definitions(method, cfg)
    second = analyze_reaching_definitions(method, cfg)
    assert first == second
    assert validate_dataflow_result(cfg, _problem(first), first.solver_result)
    with pytest.raises(ResourceLimitError, match="definition limit"):
        analyze_reaching_definitions(method, cfg,
                                     limits=ReachingDefinitionsLimits(max_definitions_per_method=1))
    with pytest.raises(ValueError, match="identities"):
        analyze_reaching_definitions(replace(method, id=replace(method.id, index=99)), cfg)


def test_definition_limit_configuration_rejects_nonpositive_values():
    with pytest.raises(ValueError):
        ReachingDefinitionsLimits(max_definitions_per_method=0)
