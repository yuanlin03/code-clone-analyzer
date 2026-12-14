import pytest

from codeclone.analysis import AnalysisConfig, analyze_java_sources, prepare_java_source
from codeclone.semantic_file_analysis import CandidateAdmission, MethodMatchingMode
from codeclone.semantic_features import EvidenceStatus


def config(mode=MethodMatchingMode.SEMANTIC_ASSISTED, **kwargs):
    return AnalysisConfig(min_clone_tokens=1, enable_static_analysis=True,
                         method_matching_mode=mode, **kwargs)


def compare(a, b, **kwargs):
    return analyze_java_sources(a, b, config(**kwargs)).static_analysis


CONST_REWRITE_A = "class A { int f(int x) { int a=2; int b=3; return x+a*b; } }"
CONST_REWRITE_B = "class B { int g(int x) { return x+6; } }"


def only_candidate(result):
    assert len(result.candidate_scores) == 1
    return result.candidate_scores[0]


def test_default_and_explicit_token_only_preserve_token_gate_and_score():
    a = prepare_java_source(CONST_REWRITE_A, AnalysisConfig(min_clone_tokens=1, enable_static_analysis=True))
    b = prepare_java_source(CONST_REWRITE_B, a.config)
    from codeclone.semantic_file_analysis import compare_semantic_files
    default = compare_semantic_files(a.static_analysis, b.static_analysis)
    explicit = compare_semantic_files(a.static_analysis, b.static_analysis,
                                      matching_mode=MethodMatchingMode.TOKEN_ONLY)
    assert default.matching_mode is MethodMatchingMode.TOKEN_ONLY
    assert default.candidate_scores == explicit.candidate_scores
    assert only_candidate(default).score == pytest.approx(0.1025978352085154)
    assert only_candidate(default).admission_reason is CandidateAdmission.REJECTED
    assert not default.selected_pairs


def test_semantic_assisted_admits_constant_rewrite_without_overwriting_token_score():
    result = compare(CONST_REWRITE_A, CONST_REWRITE_B)
    candidate = only_candidate(result)
    assert candidate.score == pytest.approx(0.1025978352085154)
    assert candidate.token_score == candidate.score
    assert candidate.admission_reason is CandidateAdmission.CONSTANT_AWARE_FALLBACK
    assert candidate.fallback_eligible is True
    assert candidate.fallback_evidence == 1.0
    assert len(result.selected_pairs) == 1
    assert result.selected_pairs[0].matching_score == candidate.score
    assert result.metrics["constant_aware_expression_similarity"].matched_mean == 1.0


def test_different_constants_are_rejected_with_actual_constant_difference():
    a = "class A { int f(int x) { return x+2*3; } }"
    b = "class B { int g(int x) { return x+7; } }"
    result = compare(a, b)
    candidate = only_candidate(result)
    assert candidate.score == pytest.approx(0.3380617018914066)
    assert candidate.admission_reason is CandidateAdmission.REJECTED
    assert candidate.fallback_eligible is False
    assert candidate.rejection_reason == "constant-aware return-expression keys differ"
    assert not result.selected_pairs
    ca = prepare_java_source(a, config()).static_analysis.methods[0].semantic
    cb = prepare_java_source(b, config()).static_analysis.methods[0].semantic
    keys_a = tuple(ca.constant_aware_expression_features.counts)
    keys_b = tuple(cb.constant_aware_expression_features.counts)
    assert any(("CONST_INT", 6, "int") == node for key in keys_a for node in _nested(key))
    assert any(("CONST_INT", 7, "int") == node for key in keys_b for node in _nested(key))


def _nested(value):
    if isinstance(value, tuple):
        yield value
        for child in value:
            yield from _nested(child)


def test_generic_local_role_collision_cannot_authorize_fallback():
    a = "class A { int f(int a) { int x=a+1; return x; } }"
    b = "class B { int g(int a) { int x=a*100; return x; } }"
    result = compare(a, b, method_matching_threshold=0.99)
    candidate = only_candidate(result)
    assert candidate.admission_reason is CandidateAdmission.REJECTED
    assert candidate.fallback_eligible is False
    assert "generic local" in candidate.rejection_reason
    assert not result.selected_pairs


def test_parameter_type_sequence_mismatch_rejects_fallback():
    a = "class A { int f(int x) { return x+6; } }"
    b = "class B { int g(boolean x) { return 6; } }"
    candidate = only_candidate(compare(a, b, method_matching_threshold=0.99))
    assert candidate.fallback_eligible is False
    assert candidate.rejection_reason == "parameter type sequences are incompatible"


def test_return_type_mismatch_rejects_fallback():
    a = "class A { int f(int x) { return x+6; } }"
    b = "class B { boolean g(int x) { return x>0; } }"
    candidate = only_candidate(compare(a, b, method_matching_threshold=0.99))
    assert candidate.fallback_eligible is False
    assert candidate.rejection_reason in {"return types are incompatible", "constant-aware return-expression keys differ"}


def test_potentially_throwing_computation_rejects_fallback():
    a = "class A { int f(int a) { int z=10/a; return a+6; } }"
    b = "class B { int g(int a) { return a+6; } }"
    result = compare(a, b, method_matching_threshold=0.99)
    candidate = only_candidate(result)
    assert candidate.admission_reason is CandidateAdmission.REJECTED
    assert candidate.fallback_eligible is False
    assert "may_throw" in candidate.rejection_reason
    method = prepare_java_source(a, config()).static_analysis.methods[0].semantic
    assert any(item.evaluation.status.value == "may_throw"
               for item in method.constant_propagation.expression_observations)


def test_definitely_throwing_computation_rejects_fallback():
    a = "class A { int f() { int z=1/0; return 6; } }"
    b = "class B { int g() { return 6; } }"
    candidate = only_candidate(compare(a, b, method_matching_threshold=0.99))
    assert candidate.fallback_eligible is False
    assert "definitely_throwing" in candidate.rejection_reason


def test_unsupported_method_rejects_fallback_but_token_matching_still_works():
    a = "class A { int f(int x) { return this.value+x; } }"
    b = "class B { int g(int x) { return this.value+x; } }"
    result = compare(a, b, method_matching_threshold=0.01)
    candidate = only_candidate(result)
    assert candidate.admission_reason is CandidateAdmission.TOKEN_THRESHOLD
    assert len(result.selected_pairs) == 1
    assert result.selected_pairs[0].semantic_comparison.cfg_similarity.status is EvidenceStatus.UNSUPPORTED


def test_unresolved_or_uninitialized_read_rejects_fallback():
    a = "class A { int f() { int x; return x; } }"
    b = "class B { int g() { return 1; } }"
    candidate = only_candidate(compare(a, b, method_matching_threshold=0.99))
    assert candidate.fallback_eligible is False
    assert "uninitialized" in candidate.rejection_reason or "no reaching definition" in candidate.rejection_reason


@pytest.mark.parametrize("body", ["while (a>0) { a=a-1; } return a;",
                                  "if (a>0) { return a; } return 0;"])
def test_loop_and_branch_control_flow_reject_fallback(body):
    a = f"class A {{ int f(int a) {{ {body} }} }}"
    b = "class B { int g(int a) { return a; } }"
    candidate = only_candidate(compare(a, b, method_matching_threshold=0.99))
    assert candidate.fallback_eligible is False
    assert "control flow" in candidate.rejection_reason


def test_empty_expression_evidence_rejects_fallback():
    result = compare("class A { void f() {} }", "class B { void g() {} }")
    assert only_candidate(result).fallback_eligible is False
    assert not result.selected_pairs


def test_ordinary_token_candidate_is_not_blocked_by_fallback_safety():
    a = "class A { int f(int a) { int z=10/a; return a+6; } }"
    b = "class B { int g(int a) { return a+6; } }"
    result = compare(a, b, method_matching_threshold=0.50)
    assert only_candidate(result).admission_reason is CandidateAdmission.TOKEN_THRESHOLD
    assert len(result.selected_pairs) == 1


def test_fallback_one_to_one_and_source_swap_symmetry():
    a = "class A { int f(int x){int p=2;int q=3;return x+p*q;} int h(int y){int u=4;int v=5;return y+u*v;} }"
    b = "class B { int g(int x){return x+6;} int k(int y){return y+20;} }"
    left = compare(a, b)
    right = compare(b, a)
    assert len(left.selected_pairs) == 2
    assert len({x.method_a for x in left.selected_pairs}) == 2
    assert len({x.method_b for x in left.selected_pairs}) == 2
    undirected_left = {(p.method_a.signature, p.method_b.signature) for p in left.selected_pairs}
    undirected_right = {(p.method_b.signature, p.method_a.signature) for p in right.selected_pairs}
    assert undirected_left == undirected_right
    assert left.metrics == right.metrics


def test_fallback_ties_are_deterministic_and_token_matches_have_priority():
    a = "class A { int f(int x){int p=2;int q=3;return x+p*q;} int h(int x){int r=1;int s=6;return x+r*s;} }"
    b = "class B { int g(int x){return x+6;} }"
    result1, result2 = compare(a, b), compare(a, b)
    assert result1.selected_pairs == result2.selected_pairs
    assert len(result1.selected_pairs) == 1
    assert result1.selected_pairs[0].semantic_comparison.constant_aware_expression_similarity.score == 1.0
    # An ordinary candidate selected at the token stage stays selected even if another method is fallback-eligible.
    mixed_a = "class C { int direct(int x){return x+6;} int folded(int x){int p=2;int q=3;return x+p*q;} }"
    mixed_b = "class D { int same(int x){return x+6;} }"
    mixed = compare(mixed_a, mixed_b, method_matching_threshold=0.50)
    assert mixed.selected_pairs[0].method_a.signature == "direct(int)->int"
    assert next(item for item in mixed.candidate_scores if item.method_a.signature == "direct(int)->int").admission_reason is CandidateAdmission.TOKEN_THRESHOLD


def test_candidate_metadata_keeps_token_score_and_rejection_reason():
    candidate = only_candidate(compare("class A { int f(int x){return x+2*3;} }",
                                       "class B { int g(int x){return x+7;} }"))
    assert candidate.token_score == candidate.score
    assert candidate.admission_reason is CandidateAdmission.REJECTED
    assert candidate.fallback_eligible is False
    assert candidate.rejection_reason


def test_semantic_aggregation_uses_selected_relation_and_original_metric_formula():
    result = compare(CONST_REWRITE_A, CONST_REWRITE_B)
    metric = result.metrics["constant_aware_expression_similarity"]
    assert metric.available_pair_count == 1
    assert metric.eligible_method_denominator == 2
    assert metric.score_sum == 1.0
    assert metric.matched_mean == 1.0
    assert metric.evidence_coverage == 1.0
    assert metric.file_evidence_score == 1.0
    assert result.matching_mode is MethodMatchingMode.SEMANTIC_ASSISTED


def test_prepared_artifacts_are_reused_during_comparison(monkeypatch):
    import codeclone.semantic_analyzer as analyzer
    a = prepare_java_source(CONST_REWRITE_A, config())
    b = prepare_java_source(CONST_REWRITE_B, config())
    def fail(*args, **kwargs):
        raise AssertionError("pair comparison reran semantic analysis")
    monkeypatch.setattr(analyzer, "prepare_semantic_method", fail)
    from codeclone.semantic_file_analysis import compare_semantic_files
    assert compare_semantic_files(a.static_analysis, b.static_analysis,
                                  matching_mode=MethodMatchingMode.SEMANTIC_ASSISTED).selected_pairs


def test_candidate_matrix_resource_limit_is_explicit():
    a = prepare_java_source("class A { int f(int x){return x;} int h(int x){return x+1;} }", config())
    b = prepare_java_source("class B { int g(int x){return x;} int k(int x){return x+2;} }", config())
    from codeclone.semantic_file_analysis import compare_semantic_files
    result = compare_semantic_files(a.static_analysis, b.static_analysis, max_candidate_method_pairs=3,
                                    matching_mode=MethodMatchingMode.SEMANTIC_ASSISTED)
    assert result.status is EvidenceStatus.RESOURCE_LIMIT
    assert not result.candidate_scores and not result.selected_pairs


def test_invalid_matching_mode_rejected():
    with pytest.raises(ValueError):
        AnalysisConfig(method_matching_mode="optimistic")
