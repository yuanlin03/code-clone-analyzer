import pytest

from codeclone.analyzer import TokenSimilarityResult, compare_java_sources
from codeclone.normalization import IdentifierMode, NormalizationConfig
from codeclone.parser import JavaSyntaxError


def compare(a, b, mode=IdentifierMode.RAW, literals=False, n=3):
    return compare_java_sources(a, b, NormalizationConfig(mode, literals), n)


def test_identical_and_whitespace_comment_changes():
    source = "class A { int f() { return 2; } }"
    assert compare(source, source).lcs_similarity == 1.0
    changed_layout = "class A{/* note */ int f ( ) { // note\n return 2 ; } }"
    result = compare(source, changed_layout)
    assert result.token_count_a == result.token_count_b
    assert result.lcs_similarity == 1.0
    assert result.ngram_cosine_similarity == 1.0


def test_identifier_modes_and_use_patterns():
    a = "class A { int f(int x) { return x + x; } }"
    renamed = "class B { int g(int y) { return y + y; } }"
    different_use = "class B { int g(int y) { return y + z; } }"
    assert compare(a, renamed, IdentifierMode.RAW).lcs_similarity < 1.0
    assert compare(a, renamed, IdentifierMode.GENERIC).lcs_similarity == 1.0
    assert compare(a, renamed, IdentifierMode.CONSISTENT).lcs_similarity == 1.0
    assert compare(a, different_use, IdentifierMode.CONSISTENT).lcs_similarity < 1.0


def test_literal_normalization_and_inserted_statement():
    a = 'class A { String f() { return "one"; } }'
    b = 'class A { String f() { return "two"; } }'
    assert compare(a, b).lcs_similarity < 1.0
    assert compare(a, b, literals=True).lcs_similarity == 1.0
    inserted = "class A { int f() { int x = 1; return 2; } }"
    base = "class A { int f() { return 2; } }"
    result = compare(base, inserted)
    assert result.lcs_length < result.token_count_b
    assert 0.0 <= result.lcs_similarity < 1.0


def test_result_shape_configs_and_errors():
    result = compare("", "")
    assert isinstance(result, TokenSimilarityResult)
    assert (result.token_count_a, result.token_count_b, result.lcs_length, result.ngram_size) == (0, 0, 0, 3)
    with pytest.raises(JavaSyntaxError):
        compare("class A {", "class B {}")
    with pytest.raises(ValueError, match="ngram_size"):
        compare("", "", n=0)


def test_literal_config_independent_per_source_mapping():
    a = "class A { int f(int x) { return x; } }"
    b = "class B { int g(int y) { return y; } }"
    result = compare(a, b, IdentifierMode.CONSISTENT)
    assert result.lcs_similarity == 1.0
    generic = compare(a, b, IdentifierMode.GENERIC)
    assert generic.ngram_cosine_similarity == 1.0
