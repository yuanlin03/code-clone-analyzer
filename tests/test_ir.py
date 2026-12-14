from codeclone.binding import BindingLimits, extract_methods
from codeclone.ir import Assignment, Binary, Block, Declaration, For, If, Parenthesized, Return, Update, While
from codeclone.parser import parse_java
from codeclone.resources import ResourceLimitError
import pytest


def methods(source, **kwargs):
    return extract_methods(parse_java(source), source, **kwargs)


def test_method_extraction_multiple_methods_overloads_and_abstract_status():
    source = "class C { int f(int x) { return x; } int f(boolean x) { return 1; } abstract void g(int y); }"
    found = methods(source)
    assert [(m.name, m.enclosing_class, m.return_type, m.id.signature) for m in found] == [
        ("f", "C", "int", "f(int)->int"),
        ("f", "C", "int", "f(boolean)->int"),
        ("g", "C", "void", "g(int)->void"),
    ]
    assert found[0].id != found[1].id
    assert found[2].status == "unsupported"
    assert found[2].diagnostics[0].code == "no_method_body"
    assert found[2].parameters == (found[2].variables[0].id,)


def test_parameter_local_expression_tree_and_independent_effects():
    source = "class C { int f(int a) { int x = a + 1; int y = x * 2; y = x + x; x = x + 1; return x; } }"
    method = methods(source)[0]
    assert method.status == "analyzable"
    assert [(v.id.index, v.name, v.kind) for v in method.variables] == [(0, "a", "parameter"), (1, "x", "local"), (2, "y", "local")]
    x_decl, y_decl, twice, read_before_write, ret = method.body.statements
    assert isinstance(x_decl.initializer, Binary)
    assert (x_decl.initializer.operator, x_decl.initializer.left.variable, x_decl.initializer.right.spelling) == ("+", method.variables[0].id, "1")
    assert isinstance(y_decl.initializer, Binary) and y_decl.initializer.operator == "*"
    assert [r.variable for r in twice.effects.reads] == [method.variables[1].id, method.variables[1].id]
    assert [r.variable for r in read_before_write.effects.reads] == [method.variables[1].id]
    assert [w.variable for w in read_before_write.effects.writes] == [method.variables[1].id]
    assert isinstance(ret, Return) and ret.value.variable == method.variables[1].id


def test_boolean_literals_unary_and_short_circuit_operator_are_preserved():
    method = methods("class C { boolean f(boolean p) { boolean q = !p && true; return q || false; } }")[0]
    assert method.status == "analyzable"
    declaration, returned = method.body.statements
    assert isinstance(declaration.initializer, Binary) and declaration.initializer.operator == "&&"
    assert declaration.initializer.left.operator == "!"
    assert declaration.initializer.right.value is True
    assert isinstance(returned.value, Binary) and returned.value.operator == "||"
    assert returned.value.right.value is False
    assert [r.variable.index for r in declaration.effects.reads] == [0]


def test_multiple_local_declarators_keep_order_and_distinct_identities():
    method = methods("class C { int f(int p) { int x=p, y=x+1; return y; } }")[0]
    x, y, ret = method.body.statements
    assert [v.id.index for v in method.variables] == [0, 1, 2]
    assert [x.variable.index, y.variable.index, ret.value.variable.index] == [1, 2, 2]
    assert [r.variable.index for r in y.effects.reads] == [1]


def test_sibling_scope_same_name_is_distinct_but_enclosing_redeclaration_rejected():
    sibling = methods("class C { void f() { { int x=1; } { int x=2; } } }")[0]
    assert sibling.status == "analyzable"
    assert [v.id for v in sibling.variables] == [type(sibling.variables[0].id)(0), type(sibling.variables[0].id)(1)]
    assert sibling.variables[0].name == sibling.variables[1].name == "x"
    assert sibling.variables[0].id != sibling.variables[1].id
    invalid = methods("class C { void f(int x) { { int x=2; } } }")[0]
    assert invalid.status == "unsupported"
    assert invalid.body is None
    assert invalid.diagnostics[0].code == "duplicate_local"


def test_uninitialized_local_has_no_write_and_out_of_scope_reference_diagnosed():
    uninitialized = methods("class C { int f() { int x; return 0; } }")[0]
    declaration = uninitialized.body.statements[0]
    assert isinstance(declaration, Declaration)
    assert declaration.initializer is None
    assert declaration.effects.writes == ()
    outside = methods("class C { int f() { { int x=1; } return x; } }")[0]
    assert outside.status == "unsupported"
    assert outside.diagnostics[0].code == "unresolved_variable"


def test_if_while_for_components_and_loop_scope():
    source = "class C { int f(int n) { int s=0; if(n>0) { s=n; } else s=1; while(s<4) s++; for(int i=0;i<n;i++) { s+=i; } return s; } }"
    method = methods(source)[0]
    assert method.status == "analyzable"
    _, branch, loop, for_loop, _ = method.body.statements
    assert isinstance(branch, If) and isinstance(branch.condition, Parenthesized)
    assert isinstance(loop, While) and isinstance(loop.condition, Parenthesized)
    assert isinstance(for_loop, For)
    assert len(for_loop.initializers) == 1 and isinstance(for_loop.initializers[0], Declaration)
    assert isinstance(for_loop.condition, Binary) and for_loop.condition.operator == "<"
    assert len(for_loop.updates) == 1 and isinstance(for_loop.updates[0], Update)
    loop_id = for_loop.initializers[0].variable
    assert for_loop.condition.left.variable == loop_id
    assert for_loop.updates[0].target.variable == loop_id
    assert method.status == "analyzable"
    after = methods("class C { int f(){ for(int i=0;i<1;i++) {} return i; } }")[0]
    assert after.status == "unsupported" and after.diagnostics[0].code == "unresolved_variable"


def test_multiple_for_initializers_updates_and_empty_components():
    source = "class C { void f() { for(int i=0,j=1; i<2; i++,j--) { if(i==1) continue; else break; } for(;;) ; } }"
    method = methods(source)[0]
    assert method.status == "analyzable"
    first, second = method.body.statements
    assert isinstance(first, For) and len(first.initializers) == 2 and len(first.updates) == 2
    assert isinstance(first.body, Block)
    assert isinstance(first.body.statements[0], If)
    assert first.body.statements[0].consequence.__class__.__name__ == "Continue"
    assert first.body.statements[0].alternative.__class__.__name__ == "Break"
    assert isinstance(second, For) and second.condition is None
    assert second.body.__class__.__name__ == "Empty"


def test_assignment_compound_increment_decrement_and_operator_order():
    method = methods("class C { void f(int x,int y) { x=y+1; x+=y; x++; --y; } }")[0]
    assign, compound, inc, dec = method.body.statements
    assert isinstance(assign, Assignment) and assign.operator == "="
    assert [r.variable.index for r in assign.effects.reads] == [1]
    assert isinstance(compound, Assignment) and compound.operator == "+="
    assert [r.variable.index for r in compound.effects.reads] == [0, 1]
    assert isinstance(inc, Update) and inc.operator == "++" and not inc.prefix
    assert isinstance(dec, Update) and dec.operator == "--" and dec.prefix
    assert [r.variable for r in inc.effects.reads] == [inc.target.variable]
    assert [w.variable for w in dec.effects.writes] == [dec.target.variable]


def test_utf8_and_crlf_source_spans_slice_original_bytes():
    for source in ["class C { int f(int x) { return x; } // λ\n}", "class C {\r\n int f(int x) {\r\n return x;\r\n }\r\n}"]:
        method = methods(source)[0]
        data = source.encode("utf-8")
        assert data[method.span.start_byte:method.span.end_byte].decode("utf-8").startswith("int f")
        ref = method.body.statements[0].value
        assert data[ref.span.start_byte:ref.span.end_byte] == b"x"
        assert ref.span.start_line >= 1 and ref.span.start_column >= 0


def test_existing_tree_is_reused_without_reparsing(monkeypatch):
    import codeclone.binding as binding
    source = "class C { int f(int x) { return x; } }"
    tree = parse_java(source)
    monkeypatch.setattr(binding, "parse_java", lambda *_: pytest.fail("must not reparse"), raising=False)
    assert methods(source)[0].status == "analyzable"
    assert extract_methods(tree, source)[0].name == "f"


def test_method_and_statement_resource_limits_are_explicit():
    source = "class C { void a() {} void b() {} }"
    with pytest.raises(ResourceLimitError, match="max_methods"):
        extract_methods(parse_java(source), source, limits=BindingLimits(max_methods=1))
    method = extract_methods(parse_java("class C { void f(){ ; ; } }"), "class C { void f(){ ; ; } }",
                             limits=BindingLimits(max_statement_units=1))[0]
    assert method.status == "unsupported" and method.body is None
    assert method.diagnostics[0].code == "resource_limit"
