import pytest

from codeclone.parser import JavaSyntaxError, parse_java


def test_valid_class_method_and_empty_comment_only():
    assert parse_java("class A { int f() { return 1; } }").root_node.has_error is False
    assert parse_java("").root_node.type == "program"
    assert parse_java("// only a comment\n/* block */").root_node.has_error is False


def test_invalid_syntax_rejected():
    with pytest.raises(JavaSyntaxError, match="Invalid Java syntax"):
        parse_java("class A { int f( { }")
