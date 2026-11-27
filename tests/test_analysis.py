import pytest

import codeclone.analysis as analysis
from codeclone.analysis import AnalysisConfig, analyze_java_sources, compare_prepared_sources, prepare_java_source
from codeclone.analyzer import compare_java_sources
from codeclone.ast_analyzer import compare_java_ast
from codeclone.clone_detector import detect_java_clones
from codeclone.normalization import IdentifierMode, NormalizationConfig
from codeclone.parser import JavaSyntaxError
from codeclone.resources import ResourceLimitError, ResourceLimits


SRC_A = "class A { int f(int x){ int y=x+1; return y*2; } }"
SRC_B = "class B { int g(int z){ int q=z+1; return q*2; } }"


def test_unified_analysis_agrees_with_standalone_metrics():
    cfg = AnalysisConfig(NormalizationConfig(IdentifierMode.CONSISTENT), 2, 5)
    result = analyze_java_sources(SRC_A, SRC_B, cfg)
    token = compare_java_sources(SRC_A, SRC_B, cfg.normalization, cfg.ngram_size)
    ast = compare_java_ast(SRC_A, SRC_B)
    clones = detect_java_clones(SRC_A, SRC_B, cfg.normalization, cfg.min_clone_tokens)
    assert (result.token_count_a, result.token_count_b) == (token.token_count_a, token.token_count_b)
    assert result.lcs_length == token.lcs_length
    assert result.lcs_similarity == token.lcs_similarity
    assert result.ngram_cosine_similarity == token.ngram_cosine_similarity
    assert result.ast_node_cosine_similarity == ast.node_cosine_similarity
    assert result.ast_edge_cosine_similarity == ast.edge_cosine_similarity
    assert result.matches == clones.matches
    assert (result.coverage_a, result.coverage_b) == (clones.coverage_a, clones.coverage_b)


def test_default_config_identical_modified_and_normalization_modes():
    assert AnalysisConfig().normalization.identifier_mode is IdentifierMode.GENERIC
    assert analyze_java_sources(SRC_A, SRC_A).lcs_similarity == 1.0
    assert analyze_java_sources(SRC_A, SRC_B).coverage_a > 0.0
    renamed = analyze_java_sources(SRC_A, SRC_B, AnalysisConfig(NormalizationConfig(IdentifierMode.RAW), min_clone_tokens=5))
    assert renamed.token_count_a == renamed.token_count_b
    for mode in IdentifierMode:
        result = analyze_java_sources(SRC_A, SRC_B, AnalysisConfig(NormalizationConfig(mode), min_clone_tokens=5))
        assert 0 <= result.lcs_similarity <= 1


def test_prepare_parses_once_and_prepared_comparison_does_not_parse(monkeypatch):
    calls = 0
    token_calls = 0
    normalize_calls = 0
    real = analysis.parse_java
    real_tokenize = analysis.tokenize_java
    real_normalize = analysis.normalize_tokens

    def counted(source):
        nonlocal calls
        calls += 1
        return real(source)

    def counted_tokenize(source, *, tree=None):
        nonlocal token_calls
        token_calls += 1
        return real_tokenize(source, tree=tree)

    def counted_normalize(tokens, config):
        nonlocal normalize_calls
        normalize_calls += 1
        return real_normalize(tokens, config)

    monkeypatch.setattr(analysis, "parse_java", counted)
    monkeypatch.setattr(analysis, "tokenize_java", counted_tokenize)
    monkeypatch.setattr(analysis, "normalize_tokens", counted_normalize)
    a = prepare_java_source(SRC_A)
    b = prepare_java_source(SRC_B)
    assert calls == 2
    assert token_calls == normalize_calls == 2
    compare_prepared_sources(a, b)
    assert calls == token_calls == normalize_calls == 2


def test_source_regions_map_original_tokens():
    src = "class A {\r\n int café(){ return 1; }\r\n}"
    result = analyze_java_sources(src, src, AnalysisConfig(min_clone_tokens=5))
    match = result.matches[0]
    assert match.region_a.start_line == 1
    assert match.region_a.start_byte == 0
    assert match.region_a.end_byte == len(src.encode())
    assert match.region_a.start_token == 0
    assert match.region_a.end_token == result.token_count_a


def test_resource_limits_and_configuration_validation():
    with pytest.raises(ValueError):
        AnalysisConfig(ngram_size=0)
    with pytest.raises(ValueError):
        ResourceLimits(max_tokens=0)
    with pytest.raises(ResourceLimitError, match="max_source_bytes"):
        prepare_java_source("class A {}", AnalysisConfig(limits=ResourceLimits(max_source_bytes=2)))
    with pytest.raises(ResourceLimitError, match="max_tokens"):
        prepare_java_source(SRC_A, AnalysisConfig(limits=ResourceLimits(max_tokens=2)))
    cfg = AnalysisConfig(min_clone_tokens=5, limits=ResourceLimits(max_dp_cells=10))
    a, b = prepare_java_source(SRC_A, cfg), prepare_java_source(SRC_B, cfg)
    with pytest.raises(ResourceLimitError, match="max_dp_cells"):
        compare_prepared_sources(a, b)
    cfg = AnalysisConfig(min_clone_tokens=5, limits=ResourceLimits(max_matches=1))
    repetitive = "class A { void f(){ x(); x(); x(); } }"
    p = prepare_java_source(repetitive, cfg)
    with pytest.raises(ResourceLimitError, match="max_matches"):
        compare_prepared_sources(p, p)


def test_syntax_errors_and_config_mismatch():
    with pytest.raises(JavaSyntaxError):
        prepare_java_source("class A {")
    a = prepare_java_source(SRC_A)
    b = prepare_java_source(SRC_B, AnalysisConfig(ngram_size=4))
    with pytest.raises(ValueError, match="same AnalysisConfig"):
        compare_prepared_sources(a, b)
