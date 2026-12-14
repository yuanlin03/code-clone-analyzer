from codeclone.binding import extract_methods
from codeclone.parser import parse_java
from codeclone.semantic_analyzer import prepare_semantic_method
from codeclone.semantic_features import (
    EvidenceStatus, compare_feature_sets, extract_cfg_features,
    extract_def_use_features,
)


def prepare(source):
    method, = extract_methods(parse_java(source), source)
    return prepare_semantic_method(method)


def test_straight_line_features_exclude_sentinels_and_keep_edges():
    prepared = prepare("class A { int f(int a) { int x=a+1; return x; } }")
    assert prepared.available
    cfg = prepared.cfg_features
    assert sum(cfg.node_counts.values()) == 2
    assert ("DECLARATION", "INITIALIZED", ("BINARY", "+", ("VARIABLE",), ("INT",))) in cfg.node_counts
    assert cfg.edge_counts
    assert all("ENTRY" not in repr(key) for key in cfg.edge_counts)


def test_branch_edges_preserve_true_false_labels():
    prepared = prepare("class A { int f(int x) { if(x>0) x=x-1; return x; } }")
    assert any(key[1] == "TRUE" for key in prepared.cfg_features.edge_counts)
    assert any(key[1] == "FALSE" for key in prepared.cfg_features.edge_counts)


def test_loop_back_edge_is_present():
    prepared = prepare("class A { int f(int x) { while(x>0) x=x-1; return x; } }")
    assert any(key[1] == "BACK" for key in prepared.cfg_features.edge_counts)


def test_break_continue_and_short_circuit_features():
    prepared = prepare("class A { int f(boolean a, boolean b) { while(a && b) { if(a) continue; break; } return 0; } }")
    labels = [key[0] for key in prepared.cfg_features.node_counts]
    assert "CONTINUE" in labels and "BREAK" in labels
    condition_vars = [node for node in prepared.cfg.nodes if node.expression is not None]
    assert sum(node.kind.value == "loop_condition" for node in condition_vars) == 2


def test_early_return_and_unreachable_statements_excluded():
    prepared = prepare("class A { int f(int x) { return x; x=2; } }")
    assert prepared.available
    assert any(prepared.cfg.nodes[node].kind.value == "assignment"
               for node in prepared.cfg.unreachable_node_ids)
    assert all(key[0][0] != "ASSIGNMENT" for key in prepared.cfg_features.node_counts)


def test_unreachable_predecessor_does_not_contribute_features():
    # Valid source cannot ordinarily create this shape; verify extraction's
    # active endpoint filtering with a copied graph containing a ghost edge.
    from dataclasses import replace
    from codeclone.cfg import CFGEdge, EdgeKind
    prepared = prepare("class A { int f(int x) { return x; } }")
    graph = prepared.cfg
    unreachable = graph.unreachable_node_ids
    if not unreachable:
        # A synthetic CFG node is appended and tied only into the reachable exit.
        from codeclone.cfg import CFGNode, NodeKind
        ghost_id = len(graph.nodes)
        ghost = CFGNode(ghost_id, NodeKind.EMPTY, graph.nodes[graph.exit_id].span)
        graph = replace(graph, nodes=graph.nodes + (ghost,),
                        edges=graph.edges + (CFGEdge(ghost_id, graph.exit_id, EdgeKind.NORMAL),),
                        unreachable_node_ids=(ghost_id,))
    features = extract_cfg_features(graph)
    assert not any("EMPTY" in repr(key) for key in features.node_counts)


def test_def_use_parameter_declaration_and_assignment_roles():
    p = prepare("class A { int f(int a) { int x=a+1; x=x*2; return x; } }")
    counts = p.def_use_features.counts
    assert p.def_use_features.edge_count == 3
    assert any(key[0][0] == "PARAMETER" for key in counts)
    assert any(key[0][0] == "DECLARATION" for key in counts)
    assert any(key[0][0] == "ASSIGNMENT" for key in counts)


def test_multiple_reaching_definitions_and_loop_self_dependency_retained():
    branch = prepare("class A { int f(boolean a) { int x=0; if(a) x=1; else x=2; return x; } }")
    ret_uses = [u for u in branch.def_use.uses if u.context == "return_value"]
    assert len(branch.def_use.definitions_reaching_use[ret_uses[0].id]) == 2
    loop = prepare("class A { int f(int n) { int x=0; while(x<n) x=x+1; return x; } }")
    assert any(loop.reaching_definitions.definitions_by_id[e.definition_id].node_id ==
               loop.def_use.uses[next(i for i, u in enumerate(loop.def_use.uses)
                                      if u.id == e.use_id)].node_id
               for e in loop.def_use.edges)
    assert any(key[1] == "SAME_NODE" for key in loop.def_use_features.counts)


def test_assignment_kill_and_parameter_role_use_resolved_identity():
    p = prepare("class A { int f(int a) { int x=1; x=2; return x; } }")
    return_use = next(use for use in p.def_use.uses if use.context == "return_value")
    reaching = p.def_use.definitions_reaching_use[return_use.id]
    assert len(reaching) == 1
    definition = p.reaching_definitions.definitions_by_id[reaching[0]]
    assert definition.kind.value == "assignment"
    assert definition.node_id != next(d.node_id for d in p.reaching_definitions.definitions
                                      if d.kind.value == "initialized_declaration")


def test_compound_update_and_repeated_reads_have_occurrence_features():
    p = prepare("class A { int f(int x,int y) { x+=y; x++; return x; } }")
    contexts = [use.context for use in p.def_use.uses]
    assert "compound_assignment_target" in contexts
    assert "assignment_value" in contexts
    assert "update_target" in contexts
    assert p.def_use_features.edge_count == len(p.def_use.edges)


def test_short_circuit_operands_are_on_separate_condition_nodes():
    p = prepare("class A { int f(boolean a,boolean b) { if(a && b) return 1; return 0; } }")
    condition_uses = [u for u in p.def_use.uses if u.context == "condition"]
    assert len(condition_uses) == 2
    assert condition_uses[0].variable != condition_uses[1].variable
    assert condition_uses[0].node_id != condition_uses[1].node_id


def test_disjoint_same_spelled_locals_do_not_merge_variable_identity():
    p = prepare("class A { int f(boolean c) { if(c) { int x=1; } else { int x=2; } return 0; } }")
    same_named = [v.id for v in p.method_ir.variables if v.name == "x"]
    assert len(same_named) == 2 and same_named[0] != same_named[1]
    assert p.available


def test_reachable_undefined_use_makes_dependence_similarity_unavailable():
    p = prepare("class A { int f() { int x; return x; } }")
    assert p.def_use_features.undefined_use_count == 1
    from codeclone.semantic_features import compare_feature_sets
    comparison = compare_feature_sets(p.cfg_features, p.cfg_features,
                                      p.def_use_features, p.def_use_features)
    assert comparison.def_use_similarity.score is None
    assert "lacks a reaching definition" in comparison.def_use_similarity.reason


def test_edge_similarity_is_zero_for_empty_against_nonempty_vector():
    from codeclone.semantic_features import CFGFeatures, compare_feature_sets
    p = prepare("class A { int f(int x) { return x; } }")
    empty_cfg = CFGFeatures({}, {}, 0, 0)
    empty_du = type(p.def_use_features)({}, 0, 0, 0, 0, 0)
    comparison = compare_feature_sets(empty_cfg, p.cfg_features, empty_du,
                                      p.def_use_features)
    assert comparison.cfg_node_similarity.score == 0.0
    assert comparison.cfg_edge_similarity.score == 0.0
    assert comparison.def_use_similarity.score == 0.0


def test_operand_order_and_repeated_occurrence_keys():
    left = prepare("class A { int f(int a,int b) { int x=a-b; return x; } }")
    right = prepare("class A { int f(int a,int b) { int x=b-a; return x; } }")
    assert left.def_use_features.counts != right.def_use_features.counts
    repeated = prepare("class A { int f(int x) { return x+x; } }")
    assert repeated.def_use_features.edge_count == 2
    use_keys = [key for key in repeated.def_use_features.counts if key[2][2] in {(0,), (1,)}]
    assert len(use_keys) == 2


def test_renaming_invariant_and_independent_reorder_def_use_vectors():
    a = prepare("class A { int f(int a) { int x=a+1; int y=x*2; return y; } }")
    b = prepare("class B { int g(int p) { int u=p+1; int v=u*2; return v; } }")
    assert a.cfg_features == b.cfg_features
    assert a.def_use_features.counts == b.def_use_features.counts
    first = prepare("class A { int f(int a,int b) { int x=a+1; int y=b*2; int z=x-y; return z; } }")
    second = prepare("class B { int g(int p,int q) { int v=q*2; int u=p+1; int w=u-v; return w; } }")
    assert first.def_use_features.counts == second.def_use_features.counts


def test_different_dependencies_have_actual_feature_differences():
    a = prepare("class A { int f(int a) { int x=a+1; int y=x*2; return y; } }")
    b = prepare("class B { int g(int a) { int x=a+1; int y=a*2; return y; } }")
    assert a.def_use_features.counts != b.def_use_features.counts
    assert set(a.def_use_features.counts) ^ set(b.def_use_features.counts)


def test_unavailable_empty_and_unsupported_policies():
    from codeclone.semantic_features import compare_feature_sets
    empty_a = prepare("class A { void f() {} }")
    empty_b = prepare("class B { void g() {} }")
    result = compare_feature_sets(empty_a.cfg_features, empty_b.cfg_features,
                                  empty_a.def_use_features, empty_b.def_use_features)
    assert result.def_use_similarity.score is None
    assert result.def_use_similarity.status is EvidenceStatus.UNAVAILABLE
    unsupported = prepare("class A { int f(int x) { return this.value; } }")
    assert unsupported.status is EvidenceStatus.UNSUPPORTED


def test_similarity_symmetry_range_and_identical_nonempty():
    a = prepare("class A { int f(int x) { int y=x+1; return y; } }")
    b = prepare("class B { int f(int x) { int y=x*2; return y; } }")
    ab = compare_feature_sets(a.cfg_features, b.cfg_features, a.def_use_features, b.def_use_features)
    ba = compare_feature_sets(b.cfg_features, a.cfg_features, b.def_use_features, a.def_use_features)
    assert ab.cfg_similarity == ba.cfg_similarity
    assert 0 <= ab.def_use_similarity.score <= 1
    same = compare_feature_sets(a.cfg_features, a.cfg_features,
                                a.def_use_features, a.def_use_features)
    assert same.def_use_similarity.score == 1.0


def test_feature_extraction_is_deterministic():
    p = prepare("class A { int f(int x) { if(x>0) x++; return x; } }")
    assert extract_cfg_features(p.cfg) == extract_cfg_features(p.cfg)
    assert extract_def_use_features(p.method_ir, p.cfg, p.reaching_definitions,
                                    p.def_use) == p.def_use_features


def test_preparation_reuses_artifact_instances_for_comparison():
    p = prepare("class A { int f(int x) { return x+1; } }")
    from codeclone.semantic_analyzer import compare_semantic_methods
    result = compare_semantic_methods(p, p)
    assert result.def_use_similarity.score == 1.0
    assert p.cfg is not None and p.reaching_definitions is not None and p.def_use is not None
