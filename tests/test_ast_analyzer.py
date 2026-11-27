from math import isfinite

import pytest

from codeclone.ast_analyzer import (
    ast_edge_counts,
    ast_node_counts,
    compare_java_ast,
)
from codeclone.parser import JavaSyntaxError, parse_java


def test_manually_verified_node_and_edge_features():
    tree = parse_java("class A {}")
    nodes = ast_node_counts(tree)
    edges = ast_edge_counts(tree)
    assert nodes == {"program": 1, "class_declaration": 1, "identifier": 1, "class_body": 1}
    assert edges == {
        ("program", "", "class_declaration"): 1,
        ("class_declaration", "name", "identifier"): 1,
        ("class_declaration", "body", "class_body"): 1,
    }


def test_identity_whitespace_comments_names_and_literals():
    source = 'class A { int f(int x) { return x + 1; } String s="hello"; }'
    assert compare_java_ast(source, source).node_cosine_similarity == 1.0
    reformatted = 'class A{/*gone*/ int f ( int x ) { // gone\n return x+1 ; } String s="hello";}'
    assert compare_java_ast(source, reformatted).node_cosine_similarity == 1.0
    assert compare_java_ast(source, reformatted).edge_cosine_similarity == 1.0
    renamed = 'class Renamed { int other(int value) { return value + 1; } String text="hello"; }'
    assert compare_java_ast(source, renamed).node_cosine_similarity == 1.0
    assert compare_java_ast(source, renamed).edge_cosine_similarity == 1.0
    literals = 'class A { int f(int x) { return x + 999; } String s="different"; }'
    assert compare_java_ast(source, literals).node_cosine_similarity == 1.0
    assert compare_java_ast(source, literals).edge_cosine_similarity == 1.0


def test_strings_and_text_blocks_are_atomic_categories():
    one = 'class A { String a="hello // /*"; String b="""first\ntext"""; }'
    two = 'class A { String z="other"; String q="""different\nbody"""; }'
    result = compare_java_ast(one, two)
    assert result.node_cosine_similarity == result.edge_cosine_similarity == 1.0
    counts = ast_node_counts(parse_java(one))
    assert counts["string_literal"] == 2
    assert "string_fragment" not in counts and "multiline_string_fragment" not in counts


def test_meaningful_operator_features_and_roles():
    plus = ast_node_counts(parse_java("class A { int f(int x) { return x + 1; } }"))
    minus = ast_node_counts(parse_java("class A { int f(int x) { return x - 1; } }"))
    assert plus["operator:+"] == 1 and minus["operator:-"] == 1
    plus_edges = ast_edge_counts(parse_java("class A { int f(int x) { return x + 1; } }"))
    assert ("binary_expression", "left", "identifier") in plus_edges
    assert ("binary_expression", "operator", "operator:+") in plus_edges
    assert ("binary_expression", "right", "integer_literal") in plus_edges

    assert compare_java_ast("class A { int f(){return 1+2;} }", "class A { int f(){return 1-2;} }").node_cosine_similarity < 1.0
    assert compare_java_ast("class A { boolean f(int x){return x<2;} }", "class A { boolean f(int x){return x>2;} }").node_cosine_similarity < 1.0
    assignment = ast_node_counts(parse_java("class A { void f(){ x += 1; x++; } }"))
    assert assignment["operator:+="] == 1 and assignment["operator:++"] == 1
    assert compare_java_ast("class A { void f(){x+=1;} }", "class A { void f(){x-=1;} }").node_cosine_similarity < 1.0
    assert compare_java_ast("class A { void f(){x++;} }", "class A { void f(){x--;} }").node_cosine_similarity < 1.0


def test_control_flow_nesting_and_edge_only_difference():
    while_src = "class A { void f(){ while(x>0) { x--; } } }"
    for_src = "class A { void f(){ for(;x>0;) { x--; } } }"
    assert "while_statement" in ast_node_counts(parse_java(while_src))
    assert "for_statement" in ast_node_counts(parse_java(for_src))
    assert compare_java_ast(while_src, for_src).node_cosine_similarity < 1.0

    flat = "class A { void f(){ if(x>0) x--; } }"
    nested = "class A { void f(){ if(x>0) { if(x>1) x--; } } }"
    assert compare_java_ast(flat, nested).edge_cosine_similarity < 1.0

    # Same retained node-type multiset, different direct parent-child roles.
    first = "class A { int f(){ return x + 1; } }"
    second = "class A { int f(){ return 1 + x; } }"
    a_nodes, b_nodes = ast_node_counts(parse_java(first)), ast_node_counts(parse_java(second))
    assert a_nodes == b_nodes
    assert ast_edge_counts(parse_java(first)) != ast_edge_counts(parse_java(second))
    assert compare_java_ast(first, second).node_cosine_similarity == 1.0
    assert compare_java_ast(first, second).edge_cosine_similarity < 1.0


def test_repeated_features_empty_invalid_symmetry_and_finite_bounds():
    repeated = ast_node_counts(parse_java("class A { int f(){return 1+1+1;} }"))
    assert repeated["integer_literal"] == 3
    assert repeated["binary_expression"] == 2
    assert compare_java_ast("", "").node_cosine_similarity == 1.0
    assert compare_java_ast("// only\n/* comment */", "").edge_cosine_similarity == 1.0
    with pytest.raises(JavaSyntaxError):
        compare_java_ast("class A {", "class B {}")

    a = "class A { int f(){return 1+2;} }"
    b = "class B { int g(){return 3*4;} }"
    ab, ba = compare_java_ast(a, b), compare_java_ast(b, a)
    assert ab.node_cosine_similarity == ba.node_cosine_similarity
    assert ab.edge_cosine_similarity == ba.edge_cosine_similarity
    for score in (ab.node_cosine_similarity, ab.edge_cosine_similarity):
        assert isfinite(score) and 0.0 <= score <= 1.0
