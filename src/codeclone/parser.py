"""Java syntax parsing through the installed Tree-sitter Java grammar."""

from tree_sitter import Language, Parser, Tree
import tree_sitter_java


class JavaSyntaxError(ValueError):
    """Raised when Tree-sitter reports malformed Java syntax."""


_PARSER = Parser(Language(tree_sitter_java.language()))


def parse_java(source: str) -> Tree:
    """Parse Java syntax; this does not perform Java semantic validation."""
    tree = _PARSER.parse(source.encode("utf-8"))
    stack = [tree.root_node]
    while stack:
        node = stack.pop()
        if node.type == "ERROR" or node.is_missing:
            detail = "missing node" if node.is_missing else "ERROR node"
            raise JavaSyntaxError(f"Invalid Java syntax: {detail} at byte {node.start_byte}")
        stack.extend(reversed(node.children))
    return tree
