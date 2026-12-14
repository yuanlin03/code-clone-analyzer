import pytest

import codeclone.analysis as analysis_module
import codeclone.batch_analyzer as batch_module
import codeclone.semantic_file_analysis as file_module
from codeclone.analysis import (
    AnalysisConfig, analyze_java_sources, compare_prepared_sources,
    prepare_java_source,
)
from codeclone.binding import BindingLimits
from codeclone.cfg import CFGLimits
from codeclone.semantic_features import EvidenceStatus
from codeclone.semantic_analyzer import SemanticLimits
from codeclone.constant_propagation import ConstantPropagationLimits
from codeclone.normalization import IdentifierMode, NormalizationConfig


def config(**kwargs):
    return AnalysisConfig(min_clone_tokens=1, enable_static_analysis=True, **kwargs)


def compare(a, b, **kwargs):
    return analyze_java_sources(a, b, config(**kwargs)).static_analysis


ORDERED_A = """class A {
 int calculate(int x) { return x * 2; }
 int sum(int a, int b) { return a + b; }
}"""
ORDERED_B = """class B {
 int add(int p, int q) { return p + q; }
 int doubleValue(int n) { return n * 2; }
}"""


def test_single_identical_method_renaming_and_class_names_match_by_body_tokens():
    result = compare("class A { int f(int x){return x*2;} }",
                     "class B { int renamed(int p){return p*2;} }")
    assert len(result.candidate_scores) == 1
    assert result.candidate_scores[0].score == 1.0
    assert len(result.selected_pairs) == 1
    assert result.selected_pairs[0].semantic_comparison.cfg_similarity.score == 1.0


def test_method_reordering_matches_by_candidate_evidence_not_declaration_order():
    result = compare(ORDERED_A, ORDERED_B)
    ids = {(item.method_a.signature, item.method_b.signature)
           for item in result.selected_pairs}
    assert ids == {("calculate(int)->int", "doubleValue(int)->int"),
                   ("sum(int,int)->int", "add(int,int)->int")}
    scores = {(item.method_a.index, item.method_b.index): item.score
              for item in result.candidate_scores}
    assert scores == {(0, 0): pytest.approx(0.2), (0, 1): 1.0,
                      (1, 0): 1.0, (1, 1): pytest.approx(0.2)}
    assert not result.unmatched_a and not result.unmatched_b


def test_overloads_have_distinct_method_identities_and_candidate_rows():
    result = compare("class A { int f(int x){return x+1;} int f(int x,int y){return x+y;} }",
                     "class B { int g(int a){return a+1;} int g(int a,int b){return a+b;} }")
    assert len({item.method_a for item in result.candidate_scores}) == 2
    assert len({item.method_b for item in result.candidate_scores}) == 2
    assert len(result.selected_pairs) == 2


def test_extra_method_is_unmatched_and_matching_coverage_is_directional():
    b = """class B {
 int add(int p, int q) { return p + q; }
 int doubleValue(int n) { return n * 2; }
 int extra(int n) { return n - 1; }
}"""
    result = compare(ORDERED_A, b)
    assert len(result.selected_pairs) == 2
    assert len(result.unmatched_b) == 1
    assert result.coverage_a == 1.0
    assert result.coverage_b == pytest.approx(2 / 3)
    assert result.symmetric_coverage == pytest.approx(4 / 5)
    metric = result.metrics["cfg_similarity"]
    assert metric.matched_mean == 1.0
    assert metric.evidence_coverage == pytest.approx(0.8)
    assert metric.file_evidence_score == pytest.approx(0.8)


def test_inventory_includes_abstract_constructors_and_unsupported_concrete_methods():
    source = """abstract class A {
      abstract int bodyless(int x);
      A() {}
      int field(int x) { return this.value; }
      int supported(int x) { return x+1; }
    }"""
    prepared = prepare_java_source(source, config())
    inventory = prepared.static_analysis.methods
    assert len(inventory) == 4
    bodyless = next(item for item in inventory if item.method.name == "bodyless")
    constructor = next(item for item in inventory if item.method.is_constructor)
    unsupported = next(item for item in inventory if item.method.name == "field")
    assert not bodyless.eligible_for_matching
    assert bodyless.kind.value == "bodyless"
    assert not constructor.eligible_for_matching
    assert constructor.kind.value == "constructor"
    assert unsupported.eligible_for_matching
    assert unsupported.kind.value == "unsupported_concrete"
    result = compare_semantic_files_for_prepared(prepared, prepared)
    assert result.source_a.total_inventoried == 4
    assert result.source_a.eligible_concrete == 2
    assert result.source_a.unsupported_concrete == 1


def compare_semantic_files_for_prepared(prepared, other=None):
    from codeclone.semantic_file_analysis import compare_semantic_files
    return compare_semantic_files(prepared.static_analysis,
                                  (other or prepared).static_analysis)


def test_resource_limited_concrete_method_remains_token_match_eligible():
    source = "class A { int f(int x) { int y=x+1; return y; } }"
    p = prepare_java_source(source, config(binding_limits=BindingLimits(max_statement_units=1)))
    entry, = p.static_analysis.methods
    assert entry.kind.value == "resource_limited"
    assert entry.eligible_for_matching
    assert entry.semantic.status is EvidenceStatus.UNSUPPORTED
    result = compare_semantic_files_for_prepared(p)
    assert len(result.selected_pairs) == 1
    assert result.selected_pairs[0].semantic_comparison.cfg_similarity.status is EvidenceStatus.UNSUPPORTED


def test_semantic_resource_limited_method_is_reported_without_losing_token_matching():
    source = "class A { int f(int x) { return x+1; } }"
    p = prepare_java_source(source, config(semantic_limits=SemanticLimits(
        cfg=CFGLimits(max_nodes=1))))
    entry, = p.static_analysis.methods
    assert entry.kind.value == "resource_limited"
    assert entry.eligible_for_matching
    assert entry.semantic.status is EvidenceStatus.RESOURCE_LIMIT
    assert compare_semantic_files_for_prepared(p).selected_pairs[0].matching_score == 1.0


def test_method_matching_uses_body_span_generic_names_and_retains_literal_values():
    a = prepare_java_source("class A { int f(int x) { return x+1; } }", config())
    b = prepare_java_source("class Renamed { int g(int p) { return p+2; } }", config())
    fa, = a.static_analysis.eligible_methods
    fb, = b.static_analysis.eligible_methods
    assert fa.method.body_span is not None
    assert fa.token_features.normalized_body_tokens[0] == "{"
    assert "A" not in fa.token_features.normalized_body_tokens
    assert fa.token_features.ngram_vector != fb.token_features.ngram_vector


def test_literal_normalization_for_matching_is_explicitly_configurable():
    cfg = config(method_matching_normalization=NormalizationConfig(
        IdentifierMode.GENERIC, True))
    a = prepare_java_source("class A { int f(int x){return x+1;} }", cfg)
    b = prepare_java_source("class B { int g(int p){return p+2;} }", cfg)
    assert (a.static_analysis.eligible_methods[0].token_features.ngram_vector
            == b.static_analysis.eligible_methods[0].token_features.ngram_vector)


def test_empty_and_short_method_evidence_is_unavailable_not_positive():
    empty = prepare_java_source("class A { void f() {} }", config())
    other = prepare_java_source("class B { void g() {} }", config())
    result = compare_semantic_files_for_prepared(empty, other)
    assert result.candidate_scores[0].score is None
    assert not result.selected_pairs
    assert result.coverage_a == 0.0


def test_threshold_rejection_and_zero_score_do_not_auto_match():
    result = compare("class A { int f(int x){return x*2;} }",
                     "class B { int g(int x){return x+2;} }",
                     method_matching_threshold=0.95)
    assert result.candidate_scores[0].score < 0.95
    assert not result.selected_pairs
    assert len(result.unmatched_a) == len(result.unmatched_b) == 1


@pytest.mark.parametrize("value", [-0.01, 1.01, float("nan"), float("inf"), True])
def test_invalid_threshold_values_rejected(value):
    with pytest.raises(ValueError, match="threshold"):
        AnalysisConfig(method_matching_threshold=value)


def test_candidate_order_and_equal_score_matching_are_deterministic_and_symmetric():
    a = "class A { int f(int x){return x+1;} int g(int y){return y+1;} }"
    b = "class B { int p(int x){return x+1;} int q(int y){return y+1;} }"
    ab = compare(a, b)
    ba = compare(b, a)
    pairs_ab = {(x.method_a.index, x.method_b.index) for x in ab.selected_pairs}
    pairs_ba = {(x.method_b.index, x.method_a.index) for x in ba.selected_pairs}
    assert pairs_ab == pairs_ba == {(0, 0), (1, 1)}
    assert [x.score for x in ab.candidate_scores] == [1.0] * 4
    assert [x.method_a.index for x in ab.selected_pairs] == [0, 1]
    assert ab.metrics == ba.metrics


def test_no_eligible_methods_has_unavailable_coverage_denominator():
    a = prepare_java_source("abstract class A { abstract int f(int x); }", config())
    b = prepare_java_source("class B { B(){} }", config())
    from codeclone.semantic_file_analysis import compare_semantic_files
    result = compare_semantic_files(a.static_analysis, b.static_analysis)
    assert result.candidate_scores == ()
    assert result.coverage_a is result.coverage_b is result.symmetric_coverage is None
    assert result.metrics["cfg_similarity"].evidence_coverage is None


def test_aggregation_counts_available_numeric_zero_separately_from_unavailable():
    result = compare("class A { int f(int x){return x+1;} }",
                     "class B { int g(int x){return x-1;} }",
                     method_matching_threshold=0.0)
    assert len(result.selected_pairs) == 1
    aggregate = result.metrics["cfg_similarity"]
    assert aggregate.available_pair_count == 1
    assert aggregate.matched_mean == 0.0
    assert aggregate.evidence_coverage == 1.0
    assert aggregate.file_evidence_score == 0.0
    # Both empty method bodies have unavailable semantic evidence, not zero.
    empty = compare("class A { void f(){} }", "class B { void g(){} }")
    assert empty.metrics["cfg_similarity"].matched_mean is None
    assert empty.metrics["cfg_similarity"].evidence_coverage == 0.0


def test_family_aggregation_uses_metric_specific_available_pairs():
    result = compare("class A { int f(int x){return x+1;} }",
                     "class B { int g(int x){return x+1;} int extra(int x){return x-1;} }")
    assert result.metrics["cfg_similarity"].available_pair_count == 1
    assert result.metrics["raw_expression_similarity"].available_pair_count == 1
    assert result.metrics["def_use_similarity"].available_pair_count == 1
    assert result.metrics["cfg_similarity"].evidence_coverage == pytest.approx(2 / 3)


def test_family_aggregation_uses_distinct_available_pair_sets():
    a = "class A { int f(int x){return x+1;} int g(int x){return x+1+2;} }"
    b = "class B { int p(int x){return x+1;} int q(int x){return x+1+2;} }"
    limits = SemanticLimits(constant_propagation=ConstantPropagationLimits(
        max_expression_observations_per_method=4))
    result = analyze_java_sources(a, b, config(semantic_limits=limits)).static_analysis
    assert len(result.selected_pairs) == 2
    assert result.metrics["cfg_similarity"].available_pair_count == 2
    assert result.metrics["raw_expression_similarity"].available_pair_count == 2
    assert result.metrics["constant_aware_expression_similarity"].available_pair_count == 1
    assert result.metrics["constant_aware_expression_similarity"].evidence_coverage == 0.5


def test_candidate_pair_resource_limit_is_explicit_and_preserves_legacy_metrics():
    source_a = "class A { int f(int x){return x+1;} int g(int x){return x+2;} }"
    source_b = "class B { int p(int x){return x+1;} int q(int x){return x+2;} }"
    result = analyze_java_sources(source_a, source_b,
                                  config(max_candidate_method_pairs=3))
    assert result.ngram_cosine_similarity >= 0.0
    assert result.static_analysis.status is EvidenceStatus.RESOURCE_LIMIT
    assert not result.static_analysis.candidate_scores
    assert "candidate method-pair limit" in result.static_analysis.diagnostics[0]


def test_static_analysis_disabled_by_default_and_performs_no_method_work(monkeypatch):
    monkeypatch.setattr(analysis_module, "prepare_semantic_file",
                        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("called")))
    result = analyze_java_sources("class A { int f(){return 1;} }",
                                  "class B { int g(){return 1;} }")
    assert result.static_analysis is None
    assert prepare_java_source("class C {} ").static_analysis is None


def test_static_preparation_reuses_existing_parse_tree(monkeypatch):
    real_parse = analysis_module.parse_java
    calls = []
    def counted(source):
        calls.append(source)
        return real_parse(source)
    monkeypatch.setattr(analysis_module, "parse_java", counted)
    prepared = prepare_java_source("class A { int f(int x){return x+1;} }", config())
    assert len(calls) == 1
    assert prepared.static_analysis.methods
    assert not hasattr(prepared, "tree")


def test_pair_comparison_reuses_semantic_artifacts(monkeypatch):
    a = prepare_java_source(ORDERED_A, config())
    b = prepare_java_source(ORDERED_B, config())
    from codeclone.semantic_analyzer import compare_semantic_methods
    by_signature = {item.method.name: item.semantic for item in a.static_analysis.methods}
    b_by_signature = {item.method.name: item.semantic for item in b.static_analysis.methods}
    baseline = compare_semantic_methods(by_signature["sum"], b_by_signature["add"])
    def fail(*args, **kwargs):
        raise AssertionError("analysis reran during comparison")
    monkeypatch.setattr(file_module, "prepare_semantic_method", fail)
    result = compare_prepared_sources(a, b)
    assert len(result.static_analysis.selected_pairs) == 2
    selected = next(item for item in result.static_analysis.selected_pairs
                    if item.method_a.signature.startswith("sum("))
    assert selected.semantic_comparison.cfg_similarity == baseline.cfg_similarity
    assert selected.semantic_comparison.def_use_similarity == baseline.def_use_similarity
    assert (selected.semantic_comparison.constant_aware_expression_similarity
            == baseline.constant_aware_expression_similarity)


def test_static_failure_does_not_change_cli_schema_v1_payload():
    from codeclone.cli import _pair_payload
    a = "class A { int f(int x){return x+1;} }"
    b = "class B { int g(int x){return x+1;} }"
    legacy = _pair_payload(analyze_java_sources(a, b))
    enabled = _pair_payload(analyze_java_sources(
        a, b, AnalysisConfig(enable_static_analysis=True)))
    assert legacy == enabled
    assert legacy["schema_version"] == 1
    assert "static_analysis" not in enabled


def test_method_inventory_source_order_is_deterministic_and_includes_bodyless():
    source = "abstract class A { abstract int a(); int b(){return 1;} }"
    p = prepare_java_source(source, config())
    assert [item.method.name for item in p.static_analysis.methods] == ["a", "b"]
    assert [item.kind.value for item in p.static_analysis.methods] == ["bodyless", "supported_scalar"]


def test_unsupported_and_supported_methods_share_matching_without_pair_discard():
    a = "class A { int f(int x){return x+1;} int u(int x){return x+this.value;} }"
    b = "class B { int g(int p){return p+1;} int v(int p){return p+this.other;} }"
    result = compare(a, b)
    assert len(result.selected_pairs) == 2
    pair = next(pair for pair in result.selected_pairs
                if pair.semantic_comparison.cfg_similarity.status is EvidenceStatus.UNSUPPORTED)
    assert pair.matching_score == 1.0
    assert result.source_b.unsupported_concrete == 1


def test_matching_threshold_default_and_pair_limit_configuration():
    assert AnalysisConfig().method_matching_threshold == 0.5
    assert AnalysisConfig().max_candidate_method_pairs == 10_000
    with pytest.raises(ValueError):
        AnalysisConfig(max_candidate_method_pairs=0)


def test_batch_prepares_each_source_and_semantic_method_once(tmp_path, monkeypatch):
    sources = ["class A { int f(int x){return x+1;} }",
               "class B { int g(int x){return x+1;} }",
               "class C { int h(int x){return x+2;} }"]
    for index, source in enumerate(sources):
        (tmp_path / f"{index}.java").write_text(source, encoding="utf-8")
    prepare_calls = []
    semantic_calls = []
    real_prepare = batch_module.prepare_java_source
    real_semantic = file_module.prepare_semantic_method
    def counted_prepare(*args, **kwargs):
        prepare_calls.append(1)
        return real_prepare(*args, **kwargs)
    def counted_semantic(*args, **kwargs):
        semantic_calls.append(1)
        return real_semantic(*args, **kwargs)
    monkeypatch.setattr(batch_module, "prepare_java_source", counted_prepare)
    monkeypatch.setattr(file_module, "prepare_semantic_method", counted_semantic)
    result = batch_module.analyze_directory(tmp_path, config(), min_tokens=1)
    assert result.analyzed_pair_count == 3
    assert len(prepare_calls) == 3
    assert len(semantic_calls) == 3
    assert sum(len(pair.analysis.static_analysis.selected_pairs) for pair in result.pairs) == 1


def test_screened_out_batch_pair_has_no_full_semantic_result(tmp_path):
    for name, source in (("a", "class A { int f(int x){return x+1;} }"),
                         ("b", "class B { int g(int x){return x*100;} }")):
        (tmp_path / f"{name}.java").write_text(source, encoding="utf-8")
    result = __import__("codeclone.batch_analyzer", fromlist=["analyze_directory"]).analyze_directory(
        tmp_path, config(), screen=True, screen_threshold=1.0, min_tokens=1)
    assert result.screened_out_pair_count == 1
    assert result.pairs[0].analysis is None
