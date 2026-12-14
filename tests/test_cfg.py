from dataclasses import replace

import pytest

from codeclone.binding import extract_methods
from codeclone.cfg import (
    CFGConstructionError, CFGEdge, CFGLimits, EdgeKind, NodeKind,
    build_cfg, validate_cfg,
)
from codeclone.ir import Assignment, Break, Continue, Declaration, For, MethodIR, Return, VariableId, While
from codeclone.parser import parse_java
from codeclone.resources import ResourceLimitError


def method(source, index=0):
    return extract_methods(parse_java(source), source)[index]


def graph(source, index=0, *, limits=None):
    return build_cfg(method(source, index), limits=limits)


def edges(g):
    return {(e.source, e.target, e.kind) for e in g.edges}


def node_ids(g, kind):
    return [n.id for n in g.nodes if n.kind is kind]


def test_empty_method_and_straight_line_edges():
    empty = graph("class C { void f() {} }")
    assert [(n.id, n.kind) for n in empty.nodes] == [(0, NodeKind.ENTRY), (1, NodeKind.EMPTY), (2, NodeKind.EXIT)]
    assert edges(empty) == {(0, 1, EdgeKind.NORMAL), (1, 2, EdgeKind.NORMAL)}
    g = graph("class C { int f(int x) { int y=x; y=y+1; return y; } }")
    assert [n.kind for n in g.nodes] == [NodeKind.ENTRY, NodeKind.DECLARATION, NodeKind.ASSIGNMENT, NodeKind.RETURN, NodeKind.EXIT]
    assert edges(g) == {(0, 1, EdgeKind.NORMAL), (1, 2, EdgeKind.NORMAL), (2, 3, EdgeKind.NORMAL), (3, 4, EdgeKind.RETURN)}


def test_initialized_and_uninitialized_declarations_have_distinct_nodes_and_effects():
    g = graph("class C { int f() { int x; int y=1; return y; } }")
    assert [n.kind for n in g.nodes] == [NodeKind.ENTRY, NodeKind.UNINITIALIZED_DECLARATION, NodeKind.DECLARATION, NodeKind.RETURN, NodeKind.EXIT]
    assert g.nodes[1].effects.writes == ()
    assert [w.variable for w in g.nodes[2].effects.writes] == [VariableId(1)]


def test_if_without_else_has_true_false_edges_into_continuations():
    g = graph("class C { int f(int x) { if(x>0) x=1; return x; } }")
    assert [n.kind for n in g.nodes] == [NodeKind.ENTRY, NodeKind.CONDITION, NodeKind.ASSIGNMENT, NodeKind.RETURN, NodeKind.EXIT]
    assert edges(g) == {
        (0, 1, EdgeKind.NORMAL), (1, 2, EdgeKind.TRUE),
        (2, 3, EdgeKind.NORMAL), (1, 3, EdgeKind.FALSE),
        (3, 4, EdgeKind.RETURN),
    }


def test_if_else_nested_and_empty_branches_merge_only_normal_paths():
    source = "class C { int f(int x) { if(x>0) { if(x>2) x=3; else x=2; } else { ; } return x; } }"
    g = graph(source)
    assert [n.kind for n in g.nodes] == [
        NodeKind.ENTRY, NodeKind.CONDITION, NodeKind.CONDITION,
        NodeKind.ASSIGNMENT, NodeKind.ASSIGNMENT, NodeKind.EMPTY,
        NodeKind.RETURN, NodeKind.EXIT,
    ]
    assert edges(g) == {
        (0, 1, EdgeKind.NORMAL),
        (1, 2, EdgeKind.TRUE), (1, 5, EdgeKind.FALSE),
        (2, 3, EdgeKind.TRUE), (2, 4, EdgeKind.FALSE),
        (3, 6, EdgeKind.NORMAL), (4, 6, EdgeKind.NORMAL),
        (5, 6, EdgeKind.NORMAL), (6, 7, EdgeKind.RETURN),
    }


def test_early_return_and_both_branches_return_make_following_code_unreachable():
    early = graph("class C { int f(int x) { if(x>0) return 1; x=2; return x; } }")
    assert edges(early) == {
        (0, 1, EdgeKind.NORMAL), (1, 2, EdgeKind.TRUE),
        (2, 5, EdgeKind.RETURN), (1, 3, EdgeKind.FALSE),
        (3, 4, EdgeKind.NORMAL), (4, 5, EdgeKind.RETURN),
    }
    both = graph("class C { int f(int x) { if(x>0) return 1; else return 2; x=3; return x; } }")
    assert (1, 2, EdgeKind.TRUE) in edges(both) and (1, 3, EdgeKind.FALSE) in edges(both)
    assert (2, 6, EdgeKind.RETURN) in edges(both) and (3, 6, EdgeKind.RETURN) in edges(both)
    assert {4, 5}.issubset(set(both.unreachable_node_ids))
    assert both.exit_id in both.reachable_node_ids


def test_while_back_false_break_continue_and_empty_body():
    g = graph("class C { void f(int x) { while(x>0) { if(x==2) continue; if(x==1) break; x--; } x=0; } }")
    condition = node_ids(g, NodeKind.LOOP_CONDITION)[0]
    update = node_ids(g, NodeKind.UPDATE)[0]
    continuation = node_ids(g, NodeKind.ASSIGNMENT)[-1]
    continue_id, break_id = node_ids(g, NodeKind.CONTINUE)[0], node_ids(g, NodeKind.BREAK)[0]
    assert (condition, node_ids(g, NodeKind.CONDITION)[0], EdgeKind.TRUE) in edges(g)
    assert (continue_id, condition, EdgeKind.CONTINUE) in edges(g)
    assert (update, condition, EdgeKind.BACK) in edges(g)
    assert (condition, continuation, EdgeKind.FALSE) in edges(g)
    assert (break_id, continuation, EdgeKind.BREAK) in edges(g)
    empty = graph("class C { void f(int x) { while(x>0) {} } }")
    cond, empty_body = node_ids(empty, NodeKind.LOOP_CONDITION)[0], node_ids(empty, NodeKind.EMPTY)[0]
    assert (cond, empty_body, EdgeKind.TRUE) in edges(empty)
    assert (empty_body, cond, EdgeKind.BACK) in edges(empty)


def test_for_execution_order_and_continue_targets_update():
    source = "class C { int f(int n) { int s=0; for(int i=0;i<n;i++) { if(i==2) continue; if(i==5) break; s+=i; } return s; } }"
    g = graph(source)
    declaration = [n.id for n in g.nodes if n.kind is NodeKind.DECLARATION]
    loop_cond = [n.id for n in g.nodes if n.kind is NodeKind.LOOP_CONDITION]
    update = node_ids(g, NodeKind.UPDATE)[0]
    cont = node_ids(g, NodeKind.CONTINUE)[0]
    brk = node_ids(g, NodeKind.BREAK)[0]
    ret = node_ids(g, NodeKind.RETURN)[0]
    assert len(declaration) == 2 and len(loop_cond) == 1
    for_cond = loop_cond[0]
    first_body_condition = node_ids(g, NodeKind.CONDITION)[0]
    assert (declaration[0], declaration[1], EdgeKind.NORMAL) in edges(g)
    assert (declaration[1], for_cond, EdgeKind.NORMAL) in edges(g)
    assert (for_cond, first_body_condition, EdgeKind.TRUE) in edges(g)
    assert (cont, update, EdgeKind.CONTINUE) in edges(g)
    assert (update, for_cond, EdgeKind.BACK) in edges(g)
    assert (brk, ret, EdgeKind.BREAK) in edges(g)
    assert (for_cond, ret, EdgeKind.FALSE) in edges(g)


def test_for_without_initializer_or_update_and_empty_components():
    no_init = graph("class C { void f(int i) { for(;i<2;i++) i++; } }")
    cond = node_ids(no_init, NodeKind.LOOP_CONDITION)[0]
    updates = node_ids(no_init, NodeKind.UPDATE)
    assert len(updates) == 2
    assert (0, cond, EdgeKind.NORMAL) in edges(no_init)
    no_update = graph("class C { void f(int i) { for(;i<2;) { if(i>1) break; i++; } } }")
    condition = node_ids(no_update, NodeKind.LOOP_CONDITION)[0]
    cont_method = method("class C { void f(int i) { for(;i<2;) { continue; } } }")
    g_continue = build_cfg(cont_method)
    c = node_ids(g_continue, NodeKind.LOOP_CONDITION)[0]
    assert (node_ids(g_continue, NodeKind.CONTINUE)[0], c, EdgeKind.CONTINUE) in edges(g_continue)
    assert (node_ids(no_update, NodeKind.UPDATE)[0], condition, EdgeKind.BACK) in edges(no_update)
    unconditional = graph("class C { void f() { for(;;) { } int x=1; } }")
    loop = node_ids(unconditional, NodeKind.LOOP_CONDITION)[0]
    body = node_ids(unconditional, NodeKind.EMPTY)[0]
    assert (loop, body, EdgeKind.TRUE) in edges(unconditional)
    assert (body, loop, EdgeKind.BACK) in edges(unconditional)
    assert not any(e.source == loop and e.kind is EdgeKind.FALSE for e in unconditional.edges)
    assert node_ids(unconditional, NodeKind.DECLARATION)[0] in unconditional.unreachable_node_ids
    assert unconditional.exit_id in unconditional.unreachable_node_ids


def test_nested_loops_route_break_and_continue_to_innermost_loop():
    g = graph("class C { void f(int i,int j) { while(i>0) { for(;j>0;j--) { if(j==2) continue; if(j==1) break; } i--; } } }")
    outer_cond, inner_cond = node_ids(g, NodeKind.LOOP_CONDITION)
    inner_update = node_ids(g, NodeKind.UPDATE)[0]
    outer_update = node_ids(g, NodeKind.UPDATE)[1]
    continues, breaks = node_ids(g, NodeKind.CONTINUE), node_ids(g, NodeKind.BREAK)
    assert (continues[0], inner_update, EdgeKind.CONTINUE) in edges(g)
    assert (breaks[0], outer_update, EdgeKind.BREAK) in edges(g)
    assert (inner_update, inner_cond, EdgeKind.BACK) in edges(g)
    assert (outer_update, outer_cond, EdgeKind.BACK) in edges(g)


def test_short_circuit_and_or_and_nested_conditions_have_exact_evaluation_edges():
    and_graph = graph("class C { int f(boolean a,boolean b) { if(a&&b) return 1; return 0; } }")
    a, b = node_ids(and_graph, NodeKind.CONDITION)
    yes, no = node_ids(and_graph, NodeKind.RETURN)
    assert edges(and_graph) == {
        (0, a, EdgeKind.NORMAL), (a, b, EdgeKind.TRUE),
        (a, no, EdgeKind.FALSE), (b, yes, EdgeKind.TRUE), (b, no, EdgeKind.FALSE),
        (yes, and_graph.exit_id, EdgeKind.RETURN), (no, and_graph.exit_id, EdgeKind.RETURN),
    }
    assert [r.variable.index for r in and_graph.nodes[a].effects.reads] == [0]
    assert [r.variable.index for r in and_graph.nodes[b].effects.reads] == [1]
    or_graph = graph("class C { int f(boolean a,boolean b) { if(a||b) return 1; return 0; } }")
    oa, ob = node_ids(or_graph, NodeKind.CONDITION)
    oy, on = node_ids(or_graph, NodeKind.RETURN)
    assert (oa, oy, EdgeKind.TRUE) in edges(or_graph)
    assert (oa, ob, EdgeKind.FALSE) in edges(or_graph)
    assert (ob, oy, EdgeKind.TRUE) in edges(or_graph)
    assert (ob, on, EdgeKind.FALSE) in edges(or_graph)
    nested = graph("class C { int f(boolean a,boolean b,boolean c) { if(a&&(b||c)) return 1; return 0; } }")
    aa, bb, cc = node_ids(nested, NodeKind.CONDITION)
    assert (aa, bb, EdgeKind.TRUE) in edges(nested)
    assert (bb, cc, EdgeKind.FALSE) in edges(nested)
    assert (aa, node_ids(nested, NodeKind.RETURN)[1], EdgeKind.FALSE) in edges(nested)
    negated = graph("class C { int f(boolean a,boolean b) { if(!(a&&b)) return 1; return 0; } }")
    na, nb = node_ids(negated, NodeKind.CONDITION)
    ntrue, nfalse = node_ids(negated, NodeKind.RETURN)
    assert (na, nb, EdgeKind.TRUE) in edges(negated)
    assert (na, ntrue, EdgeKind.FALSE) in edges(negated)
    assert (nb, nfalse, EdgeKind.TRUE) in edges(negated)
    assert (nb, ntrue, EdgeKind.FALSE) in edges(negated)


def test_short_circuit_in_return_or_assignment_value_is_rejected():
    for source in [
        "class C { boolean f(boolean a,boolean b) { return a&&b; } }",
        "class C { boolean f(boolean a,boolean b) { boolean x=a||b; return x; } }",
        "class C { boolean f(boolean a,boolean b) { boolean x=false; x=a&&b; return x; } }",
    ]:
        with pytest.raises(CFGConstructionError) as error:
            graph(source)
        assert error.value.diagnostics[0].code == "short_circuit_value"
    nested_value = "class C { boolean f(boolean a,boolean b,boolean c) { if((a&&b)==c) return true; return false; } }"
    with pytest.raises(CFGConstructionError) as error:
        graph(nested_value)
    assert error.value.diagnostics[0].code == "short_circuit_condition_shape"


def test_short_circuit_lowering_is_shared_by_while_and_for_conditions():
    while_graph = graph("class C { void f(boolean a,boolean b) { while(a&&b) { break; } } }")
    wa, wb = node_ids(while_graph, NodeKind.LOOP_CONDITION)
    assert (wa, wb, EdgeKind.TRUE) in edges(while_graph)
    assert (wa, while_graph.exit_id, EdgeKind.FALSE) in edges(while_graph)
    for_graph = graph("class C { void f(boolean a,boolean b) { for(;a||b;) { break; } } }")
    fa, fb = node_ids(for_graph, NodeKind.LOOP_CONDITION)
    assert (fa, fb, EdgeKind.FALSE) in edges(for_graph)
    assert any(e.source == fa and e.kind is EdgeKind.TRUE for e in for_graph.edges)
    assert any(e.source == fb and e.kind is EdgeKind.TRUE for e in for_graph.edges)


def test_unconditional_for_break_makes_loop_continuation_reachable():
    g = graph("class C { int f() { for(;;) { break; } return 7; } }")
    loop = node_ids(g, NodeKind.LOOP_CONDITION)[0]
    break_node = node_ids(g, NodeKind.BREAK)[0]
    returned = node_ids(g, NodeKind.RETURN)[0]
    assert (loop, break_node, EdgeKind.TRUE) in edges(g)
    assert (break_node, returned, EdgeKind.BREAK) in edges(g)
    assert returned in g.reachable_node_ids and g.exit_id in g.reachable_node_ids


def test_ineligible_methods_and_mixed_method_sources():
    source = "class C { int bad(int x) { return this.field; } int good(int y) { return y; } }"
    methods = extract_methods(parse_java(source), source)
    assert methods[0].status == "unsupported"
    with pytest.raises(CFGConstructionError):
        build_cfg(methods[0])
    assert build_cfg(methods[1]).method_id == methods[1].id


def test_break_continue_without_loop_context_are_diagnosed_for_synthetic_ir():
    good = method("class C { void f() { ; } }")
    empty = good.body.statements[0]
    invalid = replace(good, body=replace(good.body, statements=(Break(empty.span),)))
    with pytest.raises(CFGConstructionError, match="break_outside_loop"):
        build_cfg(invalid)
    invalid = replace(good, body=replace(good.body, statements=(Continue(empty.span),)))
    with pytest.raises(CFGConstructionError, match="continue_outside_loop"):
        build_cfg(invalid)


def test_source_spans_effects_and_node_ids_are_deterministic():
    source = "class C { int f(int x) { int y=x+1; return y; } }"
    m = method(source)
    g1, g2 = build_cfg(m), build_cfg(m)
    assert g1.nodes == g2.nodes and g1.edges == g2.edges
    data = source.encode()
    for node in g1.nodes:
        if node.span is not None and node.kind not in {NodeKind.ENTRY, NodeKind.EXIT}:
            assert data[node.span.start_byte:node.span.end_byte]
    declaration = next(n for n in g1.nodes if n.kind is NodeKind.DECLARATION)
    assert [r.variable for r in declaration.effects.reads] == [VariableId(0)]
    assert [w.variable for w in declaration.effects.writes] == [VariableId(1)]
    assert g1.nodes[0].kind is NodeKind.ENTRY and g1.nodes[g1.exit_id].kind is NodeKind.EXIT


def test_unreachable_nodes_and_adjacency_match_independent_traversal():
    g = graph("class C { int f() { return 1; int x=2; } }")
    assert node_ids(g, NodeKind.DECLARATION)[0] in g.unreachable_node_ids
    assert g.exit_id in g.reachable_node_ids
    for node in g.nodes:
        assert g.predecessors[node.id] == tuple(sorted({e.source for e in g.edges if e.target == node.id}))
        assert g.successors[node.id] == tuple(sorted({e.target for e in g.edges if e.source == node.id}))
    validate_cfg(g, method=method("class C { int f() { return 1; int x=2; } }"))


def test_cfg_resource_limits_never_return_partial_graphs():
    m = method("class C { int f(int x) { if(x>0) x++; return x; } }")
    with pytest.raises(ResourceLimitError, match="max_nodes"):
        build_cfg(m, limits=CFGLimits(max_nodes=2))
    with pytest.raises(ResourceLimitError, match="max_edges"):
        build_cfg(m, limits=CFGLimits(max_edges=1))
    with pytest.raises(ResourceLimitError, match="max_depth"):
        build_cfg(m, limits=CFGLimits(max_depth=1))


def test_graph_validator_detects_broken_invariant():
    g = graph("class C { int f(int x) { return x; } }")
    broken = replace(g, edges=g.edges + (CFGEdge(g.exit_id, g.entry_id, EdgeKind.NORMAL),))
    with pytest.raises(ValueError, match="entry node must have no incoming"):
        validate_cfg(broken)
