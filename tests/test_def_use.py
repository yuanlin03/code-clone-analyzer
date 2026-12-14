import pytest

from codeclone.binding import extract_methods
from codeclone.cfg import NodeKind, build_cfg
from codeclone.def_use import DefUseLimits, build_def_use_chains
from codeclone.parser import parse_java
from codeclone.reaching_definitions import (
    DefinitionKind, analyze_reaching_definitions,
)
from codeclone.resources import ResourceLimitError


def analyze(source):
    method = extract_methods(parse_java(source), source)[0]
    cfg = build_cfg(method)
    reaching = analyze_reaching_definitions(method, cfg)
    chains = build_def_use_chains(method, cfg, reaching)
    return source, method, cfg, reaching, chains


def edges_as_indices(chains):
    return {(edge.definition_id.index, edge.use_id.index) for edge in chains.edges}


def def_for(reaching, variable, kind, node_id=None):
    found = [d for d in reaching.definitions if d.variable == variable and d.kind is kind
             and (node_id is None or d.node_id == node_id)]
    assert len(found) == 1
    return found[0].id


def use_for(chains, variable, *, node_id=None, occurrence=0):
    found = [u for u in chains.uses if u.variable == variable
             and (node_id is None or u.node_id == node_id)
             and u.occurrence_index == occurrence]
    assert len(found) == 1
    return found[0].id


def test_parameter_declaration_and_assignment_definitions_reach_uses():
    _, method, cfg, reaching, chains = analyze(
        "class C { int f(int a) { int x=a+1; x=x+2; return x; } }")
    a, x = method.parameters[0], method.variables[1].id
    parameter = def_for(reaching, a, DefinitionKind.PARAMETER)
    declaration = def_for(reaching, x, DefinitionKind.INITIALIZED_DECLARATION)
    assignment = def_for(reaching, x, DefinitionKind.ASSIGNMENT)
    uses_a = use_for(chains, a)
    assignment_node = next(d.node_id for d in reaching.definitions if d.id == assignment)
    assignment_x_uses = [u.id for u in chains.uses
                         if u.variable == x and u.node_id == assignment_node]
    return_use = use_for(chains, x, node_id=next(n.id for n in cfg.nodes if n.kind is NodeKind.RETURN))
    assert chains.definitions_reaching_use[uses_a] == (parameter,)
    assert len(assignment_x_uses) == 1
    assert all(chains.definitions_reaching_use[u] == (declaration,) for u in assignment_x_uses)
    assert chains.definitions_reaching_use[return_use] == (assignment,)
    assert (parameter.index, uses_a.index) in edges_as_indices(chains)
    assert (declaration.index, return_use.index) not in edges_as_indices(chains)


def test_assignment_kills_old_definition_for_later_use():
    _, method, cfg, reaching, chains = analyze(
        "class C { int f() { int x=1; x=2; return x; } }")
    x = method.variables[0].id
    old = def_for(reaching, x, DefinitionKind.INITIALIZED_DECLARATION)
    new = def_for(reaching, x, DefinitionKind.ASSIGNMENT)
    use = use_for(chains, x, node_id=next(n.id for n in cfg.nodes if n.kind is NodeKind.RETURN))
    assert chains.definitions_reaching_use[use] == (new,)
    assert (old, use) not in {(e.definition_id, e.use_id) for e in chains.edges}


def test_branch_merge_has_two_definitions_and_no_initial_definition():
    _, method, cfg, reaching, chains = analyze(
        "class C { int f(boolean b) { int x=0; if(b) x=1; else x=2; return x; } }")
    x = method.variables[1].id
    initial = def_for(reaching, x, DefinitionKind.INITIALIZED_DECLARATION)
    branches = {d.id for d in reaching.definitions
                if d.variable == x and d.kind is DefinitionKind.ASSIGNMENT}
    use = use_for(chains, x, node_id=next(n.id for n in cfg.nodes if n.kind is NodeKind.RETURN))
    assert chains.definitions_reaching_use[use] == tuple(sorted(branches))
    assert initial not in chains.definitions_reaching_use[use]


def test_read_before_write_assignment_uses_old_definition():
    _, method, cfg, reaching, chains = analyze("class C { int f() { int x=1; x=x+1; return x; } }")
    x = method.variables[0].id
    initial = def_for(reaching, x, DefinitionKind.INITIALIZED_DECLARATION)
    assignment = def_for(reaching, x, DefinitionKind.ASSIGNMENT)
    assignment_node = next(d.node_id for d in reaching.definitions if d.id == assignment)
    rhs_use = use_for(chains, x, node_id=assignment_node)
    ret_use = use_for(chains, x, node_id=next(n.id for n in cfg.nodes if n.kind is NodeKind.RETURN))
    assert chains.definitions_reaching_use[rhs_use] == (initial,)
    assert chains.definitions_reaching_use[ret_use] == (assignment,)


def test_compound_assignment_and_increment_read_old_value_before_write():
    _, method, cfg, reaching, chains = analyze("class C { int f(int y) { int x=1; x+=y; x++; return x; } }")
    x, y = method.variables[1].id, method.variables[0].id
    init = def_for(reaching, x, DefinitionKind.INITIALIZED_DECLARATION)
    compound = def_for(reaching, x, DefinitionKind.COMPOUND_ASSIGNMENT)
    update = def_for(reaching, x, DefinitionKind.INCREMENT_DECREMENT)
    compound_node = next(d.node_id for d in reaching.definitions if d.id == compound)
    update_node = next(d.node_id for d in reaching.definitions if d.id == update)
    compound_x = use_for(chains, x, node_id=compound_node)
    compound_y = use_for(chains, y, node_id=compound_node, occurrence=1)
    update_x = use_for(chains, x, node_id=update_node)
    assert chains.definitions_reaching_use[compound_x] == (init,)
    assert chains.definitions_reaching_use[compound_y] == (def_for(reaching, y, DefinitionKind.PARAMETER),)
    assert chains.definitions_reaching_use[update_x] == (compound,)


def test_repeated_variable_uses_retain_occurrence_and_operand_identity():
    _, method, cfg, reaching, chains = analyze("class C { int f(int x) { int y=x+x; return y; } }")
    x = method.parameters[0]
    occurrences = [u for u in chains.uses if u.variable == x]
    parameter = def_for(reaching, x, DefinitionKind.PARAMETER)
    assert len(occurrences) == 2
    assert occurrences[0].id != occurrences[1].id
    assert [u.operand_path for u in occurrences] == [(0,), (1,)]
    assert all(chains.definitions_reaching_use[u.id] == (parameter,) for u in occurrences)
    assert len([e for e in chains.edges if e.definition_id == parameter]) == 2


def test_loop_carried_self_dependency_connects_static_definition_to_same_node_use():
    _, method, cfg, reaching, chains = analyze(
        "class C { int f(int n) { int x=0; while(x<n) { x=x+1; } return x; } }")
    x = method.variables[1].id
    init = def_for(reaching, x, DefinitionKind.INITIALIZED_DECLARATION)
    assignment = def_for(reaching, x, DefinitionKind.ASSIGNMENT)
    assign_node = next(d.node_id for d in reaching.definitions if d.id == assignment)
    rhs_use = use_for(chains, x, node_id=assign_node)
    assert chains.definitions_reaching_use[rhs_use] == tuple(sorted((init, assignment)))
    assert (assignment, rhs_use) in {(e.definition_id, e.use_id) for e in chains.edges}


def test_disjoint_same_spelling_variables_keep_uses_separate():
    _, method, cfg, reaching, chains = analyze(
        "class C { int f(boolean b) { if(b) { int x=1; x++; } else { int x=2; x++; } return 0; } }")
    xs = [v.id for v in method.variables if v.name == "x"]
    assert len(xs) == 2 and xs[0] != xs[1]
    for x in xs:
        update_definition = def_for(reaching, x, DefinitionKind.INCREMENT_DECREMENT)
        update_node = next(d.node_id for d in reaching.definitions if d.id == update_definition)
        update_use = use_for(chains, x, node_id=update_node)
        declaration = def_for(reaching, x, DefinitionKind.INITIALIZED_DECLARATION)
        assert chains.definitions_reaching_use[update_use] == (declaration,)


def test_short_circuit_condition_uses_are_separate_and_on_evaluation_nodes():
    _, method, cfg, reaching, chains = analyze(
        "class C { int f(boolean a,boolean b) { if(a&&b) return 1; return 0; } }")
    a, b = method.parameters
    a_use, b_use = use_for(chains, a), use_for(chains, b)
    use_a, use_b = next(u for u in chains.uses if u.id == a_use), next(u for u in chains.uses if u.id == b_use)
    assert use_a.node_id != use_b.node_id
    assert use_a.context == use_b.context == "condition"
    assert use_a.operand_path == use_b.operand_path == ()
    assert chains.definitions_reaching_use[a_use] == (def_for(reaching, a, DefinitionKind.PARAMETER),)
    assert chains.definitions_reaching_use[b_use] == (def_for(reaching, b, DefinitionKind.PARAMETER),)
    assert len([u for u in chains.uses if u.variable in {a, b}]) == 2


def test_unreachable_uses_are_retained_as_unavailable_not_analyzed():
    _, method, cfg, reaching, chains = analyze("class C { int f(int x) { return x; x++; } }")
    unreachable_update = next(n.id for n in cfg.nodes if n.kind is NodeKind.UPDATE)
    uses = [u for u in chains.uses if u.node_id == unreachable_update]
    assert len(uses) == 1 and not uses[0].reachable
    assert chains.unavailable_use_ids == (uses[0].id,)
    assert uses[0].id not in chains.definitions_reaching_use


def test_reachable_use_without_definition_gets_explicit_diagnostic():
    # Grammar-valid source that violates Java definite-assignment rules.
    _, method, cfg, reaching, chains = analyze("class C { int f() { int x; return x; } }")
    use = next(u for u in chains.uses if u.variable == method.variables[0].id)
    assert use.reachable
    assert chains.definitions_reaching_use[use.id] == ()
    assert chains.uses_without_definitions == (use.id,)
    assert chains.diagnostics[0].code == "use_without_reaching_definition"
    assert chains.diagnostics[0].span == use.span


def test_indexes_agree_edges_match_variables_and_source_spans_are_exact():
    source, method, cfg, reaching, chains = analyze(
        "class C { int f(int x) { int y=x+x; return y; } }")
    by_id = reaching.definitions_by_id
    uses = {u.id: u for u in chains.uses}
    for edge in chains.edges:
        definition = by_id[edge.definition_id]
        use = uses[edge.use_id]
        assert definition.variable == use.variable
        assert edge.use_id in chains.uses_reached_by_definition[edge.definition_id]
        assert edge.definition_id in chains.definitions_reaching_use[edge.use_id]
        expected_name = next(v.name for v in method.variables if v.id == use.variable)
        assert source.encode("utf-8")[use.span.start_byte:use.span.end_byte].decode("utf-8") == expected_name
    for use_id, definitions in chains.definitions_reaching_use.items():
        assert all(use_id in chains.uses_reached_by_definition[d] for d in definitions)
    assert [u.id.index for u in chains.uses] == list(range(len(chains.uses)))


def test_def_use_edges_include_parameter_to_use_and_have_stable_order():
    source = "class C { int f(int p) { int x=p; return x; } }"
    _, _, _, _, first = analyze(source)
    _, _, _, _, second = analyze(source)
    assert first == second
    assert all(first.edges[i] <= first.edges[i + 1] for i in range(len(first.edges) - 1))


def test_use_and_edge_resource_limits_raise_without_partial_result():
    source = "class C { int f(boolean b) { int x=0; if(b) x=1; else x=2; return x; } }"
    method = extract_methods(parse_java(source), source)[0]
    cfg = build_cfg(method)
    reaching = analyze_reaching_definitions(method, cfg)
    with pytest.raises(ResourceLimitError, match="edge limit"):
        build_def_use_chains(method, cfg, reaching, limits=DefUseLimits(max_edges_per_method=1))
    with pytest.raises(ResourceLimitError, match="occurrence limit"):
        build_def_use_chains(method, cfg, reaching,
                             limits=DefUseLimits(max_use_occurrences_per_method=1))


def test_def_use_rejects_result_from_different_method_graph():
    source = "class C { int f(int x) { return x; } }"
    method = extract_methods(parse_java(source), source)[0]
    cfg = build_cfg(method)
    rd = analyze_reaching_definitions(method, cfg)
    other = build_cfg(method)
    altered = replace_graph_edge(other)
    with pytest.raises(ValueError, match="different CFG"):
        build_def_use_chains(method, altered, rd)


def replace_graph_edge(cfg):
    from dataclasses import replace
    # A wider but still in-method span preserves CFG invariants while giving a
    # different graph signature.
    node = cfg.nodes[1]
    nodes = (cfg.nodes[0], replace(node, span=cfg.nodes[0].span)) + cfg.nodes[2:]
    return replace(cfg, nodes=nodes)
