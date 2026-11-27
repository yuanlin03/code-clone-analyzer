from itertools import product
from math import isfinite

import pytest

from codeclone.similarity import (
    lcs_length,
    lcs_similarity,
    ngram_cosine_similarity,
    ngram_counts,
)


def reference_lcs(a, b):
    table = [[0] * (len(b) + 1) for _ in range(len(a) + 1)]
    for i, left in enumerate(a, 1):
        for j, right in enumerate(b, 1):
            table[i][j] = table[i - 1][j - 1] + 1 if left == right else max(table[i - 1][j], table[i][j - 1])
    return table[-1][-1]


def test_lcs_examples_and_edges():
    assert lcs_length([], []) == 0
    assert lcs_length(["a"], []) == 0
    assert lcs_length(["a", "b", "c"], ["a", "b", "c"]) == 3
    assert lcs_length(["a", "b", "c"], ["x", "y"]) == 0
    assert lcs_length(list("ABCBDAB"), list("BDCABA")) == 4
    assert lcs_length(["x", "x", "y"], ["x", "y", "x"]) == 2
    assert lcs_length(["a", "c"], ["a", "b", "c"]) == 2
    assert lcs_length(list("abc"), list("cba")) == 1
    assert lcs_similarity([], []) == 1.0
    assert lcs_similarity(["x"], []) == 0.0


def test_lcs_symmetry_bounds_and_reference_crosscheck():
    alphabet = ("a", "b")
    sequences = [tuple(seq) for size in range(4) for seq in product(alphabet, repeat=size)]
    for a in sequences:
        for b in sequences:
            score = lcs_similarity(a, b)
            assert lcs_length(a, b) == reference_lcs(a, b)
            assert lcs_length(a, b) == lcs_length(b, a)
            assert score == lcs_similarity(b, a)
            assert 0.0 <= score <= 1.0


def test_ngram_counts_overlap_repeats_and_tuple_keys():
    assert ngram_counts(["a", "b", "a", "b"], 2) == {
        ("a", "b"): 2, ("b", "a"): 1,
    }
    # Tuple keys preserve boundaries that a naive concatenation would lose.
    assert ngram_counts(["ab", "c", "a", "bc"], 2) == {
        ("ab", "c"): 1, ("c", "a"): 1, ("a", "bc"): 1,
    }
    assert ngram_counts(["a", "b"], 3) == {}
    assert ngram_counts(["a", "b", "c"], 1) == {("a",): 1, ("b",): 1, ("c",): 1}
    for n in (0, -1):
        with pytest.raises(ValueError):
            ngram_counts([], n)


def test_cosine_examples_edge_policies_and_bounds():
    assert ngram_cosine_similarity([], [], 3) == 1.0
    assert ngram_cosine_similarity(["a"], [], 1) == 0.0
    assert ngram_cosine_similarity(["a", "b"], ["a", "b"], 3) == 1.0
    assert ngram_cosine_similarity(["a"], ["b"], 3) == 0.0
    assert ngram_cosine_similarity(["a", "b", "c"], ["a", "b", "c"], 2) == 1.0
    assert ngram_cosine_similarity(["a", "b", "c"], ["x", "y", "z"], 2) == 0.0
    # Vectors: {ab:2, ba:1} and {ab:1, ba:2}; cosine = 4/5.
    assert ngram_cosine_similarity(list("abab"), list("baba"), 2) == pytest.approx(0.8)
    assert ngram_cosine_similarity(list("abab"), list("baba"), 2) == ngram_cosine_similarity(list("baba"), list("abab"), 2)
    for a, b in (([], []), (["a"], ["b"]), (list("abab"), list("baba"))):
        score = ngram_cosine_similarity(a, b, 2)
        assert isfinite(score) and 0.0 <= score <= 1.0
    for n in (0, -2):
        with pytest.raises(ValueError):
            ngram_cosine_similarity([], [], n)
