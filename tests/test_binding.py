import pytest

from codeclone.binding import BindingLimits, extract_methods
from codeclone.parser import parse_java
from codeclone.resources import ResourceLimitError


@pytest.mark.parametrize(("snippet", "diagnostic"), [
    ("return obj.value;", "unsupported_expression"),
    ("return values[0];", "unsupported_expression"),
    ("return compute(x);", "unsupported_expression"),
    ("return new Object();", "unsupported_expression"),
    ("java.util.function.IntUnaryOperator op = y -> y + 1; return x;", "unsupported_type"),
    ("switch(x) { case 0: return 1; default: return 2; }", "unsupported_statement"),
    ("try { return 1; } catch (Exception e) { return 2; }", "unsupported_statement"),
    ("throw new RuntimeException();", "unsupported_statement"),
    ("for (String s : values) { }", "unsupported_statement"),
    ("do { x++; } while (x < 2);", "unsupported_statement"),
    ("label: while (x < 2) { break label; }", "unsupported_statement"),
    ("synchronized (this) { x++; }", "unsupported_statement"),
    ("int[] values = new int[2];", "unsupported_type"),
])
def test_unsupported_method_syntax_has_explicit_method_diagnostic(snippet, diagnostic):
    source = f"class C {{ int f(int x) {{ {snippet} }} }}"
    method = extract_methods(parse_java(source), source)[0]
    assert method.status == "unsupported"
    assert method.body is None
    assert method.diagnostics[0].code == diagnostic
    assert method.diagnostics[0].span.start_byte < method.diagnostics[0].span.end_byte


def test_field_assignment_array_assignment_and_method_call_are_not_bound_as_locals():
    examples = [
        "obj.value = x; return x;",
        "values[0] = x; return x;",
        "consume(x); return x;",
        "this.value = x; return x;",
    ]
    for body in examples:
        source = f"class C {{ int f(int x) {{ {body} }} }}"
        method = extract_methods(parse_java(source), source)[0]
        assert method.status == "unsupported"
        assert method.body is None


def test_unsupported_method_does_not_prevent_extracting_sibling_method():
    source = "class C { int bad(int x) { return obj.value; } int good(int y) { return y + 1; } }"
    bad, good = extract_methods(parse_java(source), source)
    assert bad.status == "unsupported"
    assert good.status == "analyzable"
    assert good.body.statements[0].effects.reads[0].variable == good.parameters[0]


def test_anonymous_class_methods_are_not_mistaken_for_enclosing_method():
    source = "class C { int f(int x) { Object o = new Object() { int hidden(){ return 1; } }; return x; } int g(){return 0;} }"
    found = extract_methods(parse_java(source), source)
    assert [method.name for method in found] == ["f", "g"]
    assert found[0].status == "unsupported"


def test_constructor_and_non_scalar_return_are_explicitly_unsupported():
    source = "class C { C(int x) {} String text(int x) { return \"x\"; } int ok(int x) { return x; } }"
    constructor, text_method, supported = extract_methods(parse_java(source), source)
    assert constructor.name == "C" and constructor.status == "unsupported"
    assert constructor.diagnostics[0].code == "unsupported_constructor"
    assert text_method.status == "unsupported" and text_method.diagnostics[0].code == "unsupported_type"
    assert supported.status == "analyzable"


def test_expression_nesting_depth_limit_is_reported_not_truncated():
    source = "class C { int f(int x) { return " + "(" * 20 + "x" + ")" * 20 + "; } }"
    method = extract_methods(parse_java(source), source, limits=BindingLimits(max_traversal_depth=8))[0]
    assert method.status == "unsupported"
    assert method.body is None
    assert method.diagnostics[0].code == "resource_limit"


def test_method_extraction_traversal_depth_limit_is_explicit():
    source = "class C { int f(){ return 1; } }"
    with pytest.raises(ResourceLimitError, match="max_traversal_depth"):
        extract_methods(parse_java(source), source, limits=BindingLimits(max_traversal_depth=1))
