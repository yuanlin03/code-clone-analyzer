from codeclone.binding import extract_methods
from codeclone.cfg import CFGNode
from codeclone.constant_propagation import (
    ConstantPropagationLimits, analyze_constant_propagation,
)
from codeclone.dataflow import DataflowLimits
from codeclone.def_use import build_def_use_chains
from codeclone.ir import Effects, WriteOccurrence
from codeclone.liveness import LivenessLimits
from codeclone.liveness import analyze_liveness
from codeclone.parser import parse_java
from codeclone.reaching_definitions import analyze_reaching_definitions
from dataclasses import replace
from codeclone.semantic_analyzer import (
    SemanticLimits, compare_semantic_methods, prepare_semantic_method,
)
from codeclone.semantic_features import (
    EvidenceStatus, extract_constant_aware_features,
    extract_liveness_aware_features, extract_raw_expression_features,
)


def prepare(source, *, limits=None):
    method, = extract_methods(parse_java(source), source)
    return prepare_semantic_method(method, limits=limits)


def test_dead_pure_local_is_filtered_only_from_projected_dependence_features():
    original_source = "class A { int f(int a) { int x=a+1; return x; } }"
    inserted_source = "class B { int g(int a) { int x=a+1; int z=a*100; return x; } }"
    original, inserted = prepare(original_source), prepare(inserted_source)
    assert original.available and inserted.available
    z = next(v for v in inserted.method_ir.variables if v.name == "z")
    write = next(item for item in inserted.liveness.write_liveness
                 if item.variable == z.id)
    assert write.dead_value_candidate
    assert len(inserted.liveness_aware_features.filtered_node_ids) == 1
    assert inserted.liveness_aware_features.filtered_nodes[0].span == write.span or (
        inserted.liveness_aware_features.filtered_nodes[0].span.start_byte <= write.span.start_byte
    )
    assert inserted.liveness_aware_features.filtered_counts == original.def_use_features.counts
    assert inserted.liveness_aware_features.removed_feature_occurrences == 1
    # Original immutable analysis/features remain untouched by projection.
    assert inserted.def_use_features.edge_count == 3
    comparison = compare_semantic_methods(original, inserted)
    assert comparison.liveness_aware_def_use_similarity.score == 1.0
    assert comparison.def_use_similarity.score < 1.0


def test_dead_assignment_reading_parameter_can_be_filtered():
    prepared = prepare("class A { int f(int a) { int x=a+1; x=a*2; return a; } }")
    assignments = [node for node in prepared.cfg.nodes
                   if node.kind.value == "assignment"]
    assert assignments
    assert any(item.node_id == assignments[0].id
               for item in prepared.liveness_aware_features.filtered_nodes)


def test_live_assignment_is_not_a_dead_candidate_or_filtered():
    prepared = prepare("class A { int f(int a) { int x=a+1; return x; } }")
    x = next(v for v in prepared.method_ir.variables if v.name == "x")
    assert not any(write.variable == x.id and write.dead_value_candidate
                   for write in prepared.liveness.write_liveness)
    assert not prepared.liveness_aware_features.filtered_node_ids


def test_overwritten_simple_definition_is_filtered_without_reanalysis():
    prepared = prepare("class A { int f(int a) { int x=a; x=3; return x; } }")
    x = next(v for v in prepared.method_ir.variables if v.name == "x")
    writes = [item for item in prepared.liveness.write_liveness if item.variable == x.id]
    assert [item.value_live_after for item in writes] == [False, True]
    assert len(prepared.liveness_aware_features.filtered_node_ids) == 1
    assert prepared.liveness_aware_features.filtered_node_ids[0] == writes[0].node_id


def test_unknown_divisor_dead_value_is_retained_as_potentially_throwing():
    prepared = prepare("class A { int f(int a) { int z=10/a; return a; } }")
    decision, = prepared.liveness_aware_features.candidate_explanations
    assert not decision.filtered
    assert "may_throw" in decision.reason
    observation = next(item for item in prepared.constant_propagation.expression_observations
                       if item.expression == prepared.cfg.nodes[decision.node_id].expression)
    assert observation.evaluation.potentially_throwing


def test_definitely_throwing_dead_value_is_retained():
    prepared = prepare("class A { int f(int a) { int z=1/0; return a; } }")
    decision, = prepared.liveness_aware_features.candidate_explanations
    assert not decision.filtered and "definitely_throwing" in decision.reason


def test_proven_nonzero_divisor_is_safe_for_feature_filtering():
    prepared = prepare("class A { int f(int a) { int z=a/2; return a; } }")
    assert len(prepared.liveness_aware_features.filtered_node_ids) == 1
    assert "normal" in prepared.liveness_aware_features.filtered_nodes[0].reason


def test_throwing_nested_subexpression_prevents_filtering():
    prepared = prepare("class A { int f(int a) { int z=10/(a-1); return a; } }")
    decision, = prepared.liveness_aware_features.candidate_explanations
    assert not decision.filtered and "may_throw" in decision.reason


def test_uninitialized_read_is_not_hidden_by_dead_value_projection():
    prepared = prepare("class A { int f(int a) { int z; int w=z+1; return a; } }")
    decision, = prepared.liveness_aware_features.candidate_explanations
    assert not decision.filtered
    assert "without a reaching definition" in decision.reason
    assert prepared.liveness_aware_features.undefined_use_count == 1
    score = compare_semantic_methods(prepared, prepared).liveness_aware_def_use_similarity
    assert score.score is None and score.status is EvidenceStatus.UNAVAILABLE


def test_may_uninitialized_branch_read_prevents_dead_value_filtering():
    prepared = prepare("class A { int f(boolean a) { int x; if (a) { x=1; } int z=x+1; return 0; } }")
    x = next(v for v in prepared.method_ir.variables if v.name == "x")
    z = next(v for v in prepared.method_ir.variables if v.name == "z")
    # The may-analysis sees the branch assignment, but constant propagation
    # correctly reports that the read is not initialized on every path.
    x_use = next(use for use in prepared.def_use.uses if use.variable == x.id and use.reachable)
    assert prepared.def_use.definitions_reaching_use[x_use.id]
    z_write = next(write for write in prepared.liveness.write_liveness if write.variable == z.id)
    assert z_write.dead_value_candidate
    decision = next(item for item in prepared.liveness_aware_features.candidate_explanations
                    if item.node_id == z_write.node_id)
    assert not decision.filtered
    assert "uncertain" in decision.reason


def test_unreachable_writes_conditions_and_returns_are_never_filtered():
    prepared = prepare("class A { int f(int a) { if(a>0) return a; else return 0; int z=a*2; } }")
    filtered = set(prepared.liveness_aware_features.filtered_node_ids)
    assert not filtered
    assert any(not item.reachable for item in prepared.liveness.write_liveness)
    assert all(prepared.cfg.nodes[node].kind.value not in {
        "condition", "loop_condition", "return", "break", "continue"
    } for node in filtered)


def test_compound_updates_are_retained_by_initial_simple_write_whitelist():
    prepared = prepare("class A { int f(int a) { int x=a; x+=2; return a; } }")
    compound = next(node for node in prepared.cfg.nodes
                    if node.kind.value == "assignment" and node.statement.operator == "+=")
    assert compound.id not in prepared.liveness_aware_features.filtered_node_ids
    assert any(item.node_id == compound.id and not item.filtered
               for item in prepared.liveness_aware_features.candidate_explanations)


def test_synthetic_multiple_writes_are_retained_conservatively():
    source = "class A { int f() { int x=1; x=2; return 0; } }"
    method, = extract_methods(parse_java(source), source)
    base = prepare(source)
    target = next(node for node in base.cfg.nodes
                  if node.kind.value == "assignment")
    duplicate = WriteOccurrence(target.effects.writes[0].variable,
                                target.effects.writes[0].span)
    changed = replace(target, effects=Effects(target.effects.reads,
                                              target.effects.writes + (duplicate,)))
    nodes = tuple(changed if node.id == target.id else node for node in base.cfg.nodes)
    graph = replace(base.cfg, nodes=nodes)
    reaching = analyze_reaching_definitions(method, graph)
    chains = build_def_use_chains(method, graph, reaching)
    live = analyze_liveness(method, graph)
    constants = analyze_constant_propagation(method, graph)
    filtered = extract_liveness_aware_features(method, graph, reaching, chains,
                                               live, constant_result=constants)
    assert target.id not in filtered.filtered_node_ids
    assert any(item.node_id == target.id and not item.filtered
               and "one write" in item.reason
               for item in filtered.candidate_explanations)


def test_noniterative_filter_does_not_cascade_through_dead_computation_chain():
    prepared = prepare("class A { int f(int a) { int z=a*2; int w=z+3; return a; } }")
    z = next(v for v in prepared.method_ir.variables if v.name == "z")
    w = next(v for v in prepared.method_ir.variables if v.name == "w")
    z_write = next(item for item in prepared.liveness.write_liveness if item.variable == z.id)
    w_write = next(item for item in prepared.liveness.write_liveness if item.variable == w.id)
    assert z_write.value_live_after is True
    assert w_write.dead_value_candidate
    assert prepared.liveness_aware_features.filtered_node_ids == (w_write.node_id,)


def test_expression_parameter_roles_and_renaming_invariance():
    a = prepare("class A { int f(int x) { return x+6; } }")
    b = prepare("class B { int g(int value) { return value+6; } }")
    assert a.raw_expression_features.counts == b.raw_expression_features.counts
    assert a.constant_aware_expression_features.counts == b.constant_aware_expression_features.counts
    other_position = prepare("class C { int h(int unused,int y) { return y+6; } }")
    assert a.raw_expression_features.counts != other_position.raw_expression_features.counts


def test_raw_expression_preserves_operand_order_and_typed_literals():
    a = prepare("class A { int f(int x) { return x-2; } }")
    b = prepare("class B { int f(int x) { return 2-x; } }")
    assert a.raw_expression_features.counts != b.raw_expression_features.counts
    assert ("RETURN", ("BINARY", "-", "int",
                        ("VARIABLE", "int", ("PARAMETER", 0, "int")),
                        ("INT_LITERAL", 2, "int"))) in a.raw_expression_features.counts
    boolean = prepare("class B { boolean f(boolean x) { return x & true; } }")
    assert any("BOOLEAN_LITERAL" in repr(key) for key in boolean.raw_expression_features.counts)


def test_constant_folds_known_subtree_but_keeps_unknown_root_structure():
    prepared = prepare("class A { int f(int x) { return x+2*3; } }")
    key, = prepared.constant_aware_expression_features.counts
    assert key == ("RETURN", ("BINARY", "+", "int",
                              ("VARIABLE", "int", ("PARAMETER", 0, "int")),
                              ("CONST_INT", 6, "int")))
    assert any(fold.constant == ("CONST_INT", 6, "int")
               for fold in prepared.constant_aware_expression_features.folds)


def test_constant_propagates_through_local_read():
    prepared = prepare("class A { int f(int x) { int a=6; return x+a; } }")
    key, = prepared.constant_aware_expression_features.counts
    assert key[1][4] == ("CONST_INT", 6, "int")


def test_different_constants_are_preserved_in_constant_aware_keys():
    six = prepare("class A { int f(int x) { return x+2*3; } }")
    seven = prepare("class B { int f(int x) { return x+7; } }")
    assert six.constant_aware_expression_features.counts != seven.constant_aware_expression_features.counts
    result = compare_semantic_methods(six, seven)
    assert result.constant_aware_expression_similarity.score < 1.0
    assert "CONST_INT', 6, 'int" in repr(six.constant_aware_expression_features.counts)
    assert "CONST_INT', 7, 'int" in repr(seven.constant_aware_expression_features.counts)


def test_java_overflow_constant_is_typed_and_wrapped():
    prepared = prepare("class A { int f() { return 2147483647+1; } }")
    assert prepared.constant_aware_expression_features.counts == {
        ("RETURN", ("CONST_INT", -2147483648, "int")): 1
    }


def test_throwing_expression_structure_is_not_folded():
    prepared = prepare("class A { int f() { return 1/0; } }")
    key, = prepared.constant_aware_expression_features.counts
    assert key[1][0:3] == ("BINARY", "/", "int")
    assert key[1][3] == ("CONST_INT", 1, "int")
    assert key[1][4] == ("CONST_INT", 0, "int")
    root_span = next(node.expression.span for node in prepared.cfg.nodes
                     if node.kind.value == "return")
    assert not any(fold.span == root_span
                   for fold in prepared.constant_aware_expression_features.folds)


def test_uninitialized_and_distinct_branch_constants_do_not_fold():
    uninitialized = prepare("class A { int f() { int x; return x; } }")
    assert next(iter(uninitialized.constant_aware_expression_features.counts))[1][0] == "VARIABLE"
    branch = prepare("class A { int f(boolean b) { int x; if(b)x=3;else x=5; return x; } }")
    assert next(iter(k for k in branch.constant_aware_expression_features.counts
                     if k[0] == "RETURN"))[1][0] == "VARIABLE"


def test_unsupported_method_has_explicit_status_for_new_families():
    prepared = prepare("class A { int f(int x) { return compute(x); } }")
    assert prepared.status is EvidenceStatus.UNSUPPORTED
    assert prepared.liveness_aware_status is EvidenceStatus.UNSUPPORTED
    assert prepared.raw_expression_status is EvidenceStatus.UNSUPPORTED
    assert prepared.constant_aware_status is EvidenceStatus.UNSUPPORTED
    comparison = compare_semantic_methods(prepared, prepared)
    assert comparison.raw_expression_similarity.status is EvidenceStatus.UNSUPPORTED


def test_same_branch_constant_and_loop_invariant_are_folded():
    branch = prepare("class A { int f(boolean b) { int x; if(b)x=3;else x=3; return x; } }")
    return_key = next(k for k in branch.constant_aware_expression_features.counts if k[0] == "RETURN")
    assert return_key[1] == ("CONST_INT", 3, "int")
    loop = prepare("class A { int f(int n) { int x=0; int k=6; while(x<n){x=x+1;} return x+k; } }")
    return_key = next(k for k in loop.constant_aware_expression_features.counts if k[0] == "RETURN")
    assert return_key[1][0] == "BINARY"
    assert return_key[1][3][0] == "VARIABLE"
    assert return_key[1][4] == ("CONST_INT", 6, "int")


def test_raw_and_constant_features_use_same_short_circuit_occurrences():
    prepared = prepare("class A { int f(boolean a,boolean b) { if(a&&b) return 1; return 0; } }")
    raw_conditions = [key for key in prepared.raw_expression_features.counts if key[0] == "CONDITION"]
    const_conditions = [key for key in prepared.constant_aware_expression_features.counts if key[0] == "CONDITION"]
    assert len(raw_conditions) == len(const_conditions) == 2
    assert all(key[1][0] == "VARIABLE" for key in raw_conditions)


def test_return_and_condition_contexts_are_distinct_and_empty_is_unavailable():
    prepared = prepare("class A { int f(int x) { if(x>0) return x; return 0; } }")
    contexts = {key[0] for key in prepared.raw_expression_features.counts}
    assert contexts == {"RETURN", "CONDITION"}
    empty = prepare("class A { void f() { int x=1; } }")
    assert empty.raw_expression_status is EvidenceStatus.AVAILABLE
    assert empty.raw_expression_features.expression_count == 0
    empty_body = prepare("class B { void f() {} }")
    assert empty_body.status is EvidenceStatus.AVAILABLE
    assert empty_body.raw_expression_features.counts == {}
    comparison = compare_semantic_methods(empty, empty)
    assert comparison.raw_expression_similarity.score is None
    assert comparison.raw_expression_similarity.status is EvidenceStatus.UNAVAILABLE
    has_expr = prepare("class C { int g(int x) { return x; } }")
    assert compare_semantic_methods(empty, has_expr).constant_aware_expression_similarity.score == 0.0


def test_liveness_aware_empty_vector_policy_and_original_feature_preservation():
    empty = prepare("class A { int f() { int z=1; return 0; } }")
    nonempty = prepare("class B { int g(int x) { return x; } }")
    assert empty.liveness_aware_features.filtered_counts == {}
    assert empty.liveness_aware_features.original_counts == empty.def_use_features.counts
    comparison = compare_semantic_methods(empty, nonempty)
    assert comparison.liveness_aware_def_use_similarity.score == 0.0
    no_evidence = compare_semantic_methods(empty, empty)
    assert no_evidence.liveness_aware_def_use_similarity.score is None


def test_raw_and_constant_expression_similarity_symmetry_and_bounds():
    a = prepare("class A { int f(int x) { return x+2*3; } }")
    b = prepare("class B { int f(int x) { return x+6; } }")
    ab = compare_semantic_methods(a, b)
    ba = compare_semantic_methods(b, a)
    assert ab.raw_expression_similarity.score == ba.raw_expression_similarity.score
    assert ab.constant_aware_expression_similarity.score == ba.constant_aware_expression_similarity.score == 1.0
    assert 0 <= ab.raw_expression_similarity.score <= 1


def test_expression_vectors_and_folding_evidence_are_deterministic():
    source = "class A { int f(int x) { int y=2*3; return x+y; } }"
    first, second = prepare(source), prepare(source)
    assert first.raw_expression_features == second.raw_expression_features
    assert first.constant_aware_expression_features == second.constant_aware_expression_features


def test_family_specific_resource_failures_preserve_base_and_raw_metrics():
    source = "class A { int f(int x) { return x+1; } }"
    cp_limited = prepare(source, limits=SemanticLimits(
        constant_propagation=ConstantPropagationLimits(
            dataflow=DataflowLimits(max_worklist_operations=1))))
    assert cp_limited.status is EvidenceStatus.AVAILABLE
    assert cp_limited.constant_propagation_status is EvidenceStatus.RESOURCE_LIMIT
    assert cp_limited.raw_expression_status is EvidenceStatus.AVAILABLE
    assert cp_limited.def_use_features is not None
    assert cp_limited.constant_aware_expression_features is None
    self_cmp = compare_semantic_methods(cp_limited, cp_limited)
    assert self_cmp.constant_aware_expression_similarity.status is EvidenceStatus.RESOURCE_LIMIT
    assert self_cmp.raw_expression_similarity.score == 1.0

    live_limited = prepare(source, limits=SemanticLimits(
        liveness=LivenessLimits(dataflow=DataflowLimits(max_worklist_operations=1))))
    assert live_limited.status is EvidenceStatus.AVAILABLE
    assert live_limited.liveness_status is EvidenceStatus.RESOURCE_LIMIT
    assert live_limited.def_use_features is not None
    assert live_limited.constant_aware_expression_features is not None
    assert live_limited.liveness_aware_features is None


def test_public_raw_extractor_does_not_require_constant_analysis():
    source = "class A { int f(int x) { return x+6; } }"
    method, = extract_methods(parse_java(source), source)
    prepared = prepare(source)
    raw = extract_raw_expression_features(method, prepared.cfg)
    assert raw == prepared.raw_expression_features
    with __import__("pytest").raises(ValueError, match="require converged"):
        extract_constant_aware_features(method, prepared.cfg, None)


def test_prepared_pair_comparison_does_not_rerun_any_analysis(monkeypatch):
    import codeclone.semantic_analyzer as analyzer
    p = prepare("class A { int f(int x) { return x+1; } }")
    monkeypatch.setattr(analyzer, "build_cfg", lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError()))
    monkeypatch.setattr(analyzer, "analyze_reaching_definitions", lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError()))
    monkeypatch.setattr(analyzer, "build_def_use_chains", lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError()))
    monkeypatch.setattr(analyzer, "analyze_liveness", lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError()))
    monkeypatch.setattr(analyzer, "analyze_constant_propagation", lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError()))
    result = analyzer.compare_semantic_methods(p, p)
    assert result.constant_aware_expression_similarity.score == 1.0
