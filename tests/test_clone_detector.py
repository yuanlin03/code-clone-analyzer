from itertools import product

import pytest

from codeclone.clone_detector import (
    CloneDetectionResult,
    TokenMatch,
    detect_java_clones,
    extract_source_fragment,
    find_token_matches,
    interval_union_length,
)
from codeclone.normalization import IdentifierMode, NormalizationConfig
from codeclone.parser import JavaSyntaxError
from codeclone.tokenizer import tokenize_java


def reference_matches(a, b, minimum):
    found = set()
    for start_a in range(len(a)):
        for start_b in range(len(b)):
            length = 0
            while start_a + length < len(a) and start_b + length < len(b) and a[start_a + length] == b[start_b + length]:
                length += 1
            if length >= minimum:
                found.add((start_a, start_a + length, start_b, start_b + length))
    maximal = [
        TokenMatch(*candidate) for candidate in found
        if not (candidate[0] > 0 and candidate[2] > 0 and a[candidate[0] - 1] == b[candidate[2] - 1])
        and not (candidate[1] < len(a) and candidate[3] < len(b) and a[candidate[1]] == b[candidate[3]])
    ]
    return sorted(maximal, key=lambda match: (-match.length, match.start_a, match.start_b))


def test_exact_ranges_threshold_and_maximality():
    assert find_token_matches([], ["a"], 1) == []
    assert find_token_matches(["a"], ["b"], 1) == []
    assert find_token_matches(["a", "b"], ["a", "b"], 3) == []
    assert find_token_matches(["a", "b"], ["a", "b"], 2) == [TokenMatch(0, 2, 0, 2)]
    assert find_token_matches(["x", "a", "b", "c", "y"], ["q", "a", "b", "c", "r"], 3) == [TokenMatch(1, 4, 1, 4)]
    assert find_token_matches(["a", "b", "c"], ["x", "y", "z"], 1) == []
    assert find_token_matches(["a", "b", "c"], ["x", "a", "b", "c", "y"], 1) == [TokenMatch(0, 3, 1, 4)]


def test_multiple_repeated_overlapping_matches_and_ordering():
    actual = find_token_matches(list("abcXabc"), list("abcYabc"), 2)
    assert actual == [TokenMatch(0, 3, 0, 3), TokenMatch(0, 3, 4, 7), TokenMatch(4, 7, 0, 3), TokenMatch(4, 7, 4, 7)]
    assert find_token_matches(list("aaaa"), list("aaa"), 2) == [
        TokenMatch(0, 3, 0, 3), TokenMatch(1, 4, 0, 3),
        TokenMatch(0, 2, 1, 3), TokenMatch(2, 4, 0, 2),
    ]
    # A long match never reports contained shorter matches.
    assert find_token_matches(list("abcdef"), list("abcdef"), 2) == [TokenMatch(0, 6, 0, 6)]
    with pytest.raises(ValueError):
        find_token_matches([], [], 0)
    with pytest.raises(ValueError):
        find_token_matches([], [], True)


def test_matches_crosscheck_bruteforce_for_small_sequences():
    alphabet = ("a", "b")
    sequences = [tuple(seq) for size in range(5) for seq in product(alphabet, repeat=size)]
    for a in sequences:
        for b in sequences:
            for minimum in (1, 2, 3):
                assert find_token_matches(a, b, minimum) == reference_matches(a, b, minimum)


def test_interval_union_and_coverage_do_not_double_count():
    assert interval_union_length([]) == 0
    assert interval_union_length([(0, 3), (2, 6), (8, 10)]) == 8
    result = detect_java_clones(
        "class A { void f(){ a(); a(); } }",
        "class B { void f(){ a(); } }",
        min_tokens=4,
    )
    assert result.covered_tokens_a <= result.token_count_a
    assert result.covered_tokens_b <= result.token_count_b
    assert 0 <= result.coverage_a <= 1 and 0 <= result.coverage_b <= 1
    assert result.covered_tokens_a == interval_union_length([(m.region_a.start_token, m.region_a.end_token) for m in result.matches])


def test_source_mapping_whitespace_comments_utf8_crlf_and_fragments():
    a = "class A {\r\n  int café(){ return \"值\"; }\r\n}"
    b = "class B {\r\n  int autre(){ /*keep inside span*/ return \"别\"; }\r\n}"
    config = NormalizationConfig(IdentifierMode.GENERIC, normalize_literals=True)
    result = detect_java_clones(a, b, config, min_tokens=8)
    assert result.matches
    source_tokens = tokenize_java(a)
    match = next((m for m in result.matches if "值" in extract_source_fragment(a, m.region_a)), result.matches[0])
    region = match.region_a
    first, last = source_tokens[region.start_token], source_tokens[region.end_token - 1]
    assert (region.start_byte, region.end_byte) == (first.start_byte, last.end_byte)
    assert (region.start_line, region.start_column) == (first.start_line, first.start_column)
    assert (region.end_line, region.end_column) == (last.end_line, last.end_column)
    fragment = extract_source_fragment(a, region)
    assert a.encode()[region.start_byte:region.end_byte].decode() == fragment
    assert "\r\n" in fragment or region.start_line < region.end_line
    assert "café" in a and len("café".encode()) > len("café")


def test_normalization_options_literal_handling_and_java_errors():
    first = "class A { int f(int x){ return x + 1; } }"
    renamed = "class B { int g(int y){ return y + 1; } }"
    raw = detect_java_clones(first, renamed, NormalizationConfig(IdentifierMode.RAW), 8)
    generic = detect_java_clones(first, renamed, min_tokens=8)
    consistent = detect_java_clones(first, renamed, NormalizationConfig(IdentifierMode.CONSISTENT), 8)
    assert len(generic.matches) >= len(raw.matches)
    assert generic.matches and consistent.matches

    literal_a = 'class A { String f(){ return "one"; } }'
    literal_b = 'class A { String f(){ return "two"; } }'
    no_literals = detect_java_clones(literal_a, literal_b, min_tokens=8)
    normalized_literals = detect_java_clones(literal_a, literal_b, NormalizationConfig(IdentifierMode.GENERIC, True), 8)
    assert len(normalized_literals.matches) >= len(no_literals.matches)
    with pytest.raises(JavaSyntaxError):
        detect_java_clones("class A {", "class B {}", min_tokens=2)


def test_empty_source_coverage_and_immutable_results():
    result = detect_java_clones("", "// comment only", min_tokens=1)
    assert isinstance(result, CloneDetectionResult)
    assert result.matches == ()
    assert result.token_count_a == result.token_count_b == 0
    assert result.coverage_a == result.coverage_b == 0.0
