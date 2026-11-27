"""Tree-sitter based Java token extraction."""

from .models import Token
from .parser import parse_java
from tree_sitter import Tree

_LITERALS = {"string_literal", "character_literal", "decimal_integer_literal",
             "hex_integer_literal", "octal_integer_literal", "binary_integer_literal",
             "decimal_floating_point_literal", "hex_floating_point_literal",
             "true", "false", "null_literal"}
_COMMENTS = {"line_comment", "block_comment"}


def tokenize_java(source: str, *, tree: Tree | None = None) -> list[Token]:
    """Extract significant Java tokens in source order with UTF-8 positions."""
    data = source.encode("utf-8")
    if tree is None:
        tree = parse_java(source)
    # Tree-sitter points are (zero-based row, byte column); adjust line only.
    out: list[Token] = []

    def visit(node):
        if node.type in _COMMENTS:
            return
        if node.type == "program" and node.child_count == 0:
            return
        if node.type in _LITERALS or node.type in {"identifier", "type_identifier"} or node.child_count == 0:
            if node.type in {"string_fragment", "multiline_string_fragment"}:
                return
            if node.type in {"\"", "\"\"\""}:
                return
            raw = data[node.start_byte:node.end_byte]
            text = raw.decode("utf-8")
            if text.isspace():
                return
            out.append(Token(node.type, text, node.start_byte, node.end_byte,
                             node.start_point.row + 1, node.end_point.row + 1,
                             node.start_point.column, node.end_point.column))
            return
        for child in node.children:
            visit(child)

    visit(tree.root_node)
    return out
