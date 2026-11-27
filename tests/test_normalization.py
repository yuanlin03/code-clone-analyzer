from codeclone.normalization import IdentifierMode, NormalizationConfig, normalize_tokens
from codeclone.tokenizer import tokenize_java


def norm(source, mode, literals=False):
    return normalize_tokens(tokenize_java(source), NormalizationConfig(mode, literals))


def test_identifier_modes_and_reset():
    source = "class A { int f(int x) { return x; } }"
    raw = norm(source, IdentifierMode.RAW)
    generic = norm(source, IdentifierMode.GENERIC)
    consistent = norm(source, IdentifierMode.CONSISTENT)
    assert raw[1] == "A" and generic[1] == "<ID>"
    assert consistent[1] == "<ID_0>" and consistent[4] == "<ID_1>"
    assert consistent[11] == consistent[7] == "<ID_2>"
    assert norm(source, IdentifierMode.CONSISTENT) == consistent


def test_literals_optional_and_placeholders_reserved():
    tokens = tokenize_java('class A { String s="x"; int n=1; }')
    raw = normalize_tokens(tokens, NormalizationConfig(IdentifierMode.RAW))
    normalized = normalize_tokens(tokens, NormalizationConfig(IdentifierMode.RAW, True))
    assert '"x"' in raw and "1" in raw
    assert "<STRING>" in normalized and "<INTEGER>" in normalized
    assert "<ID>" not in normalized


def test_renamed_equivalence_and_use_pattern_distinction():
    a = "class A { int f(int x) { return x + x; } }"
    b = "class B { int g(int y) { return y + y; } }"
    c = "class B { int g(int y) { return y + z; } }"
    assert norm(a, IdentifierMode.CONSISTENT) == norm(b, IdentifierMode.CONSISTENT)
    assert norm(a, IdentifierMode.CONSISTENT) != norm(c, IdentifierMode.CONSISTENT)
