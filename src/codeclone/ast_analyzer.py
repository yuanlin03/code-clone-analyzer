"""Lightweight structural features projected from Tree-sitter's Java CST.

This projection is an AST-like frequency model, not a compiler semantic AST.
"""

from collections import Counter
from dataclasses import dataclass
from tree_sitter import Node, Tree

from .parser import parse_java
from .similarity import cosine_similarity_counts


_COMMENTS = {"line_comment", "block_comment"}
_IDENTIFIERS = {"identifier", "type_identifier"}
_STRING_NODES = {"string_literal"}
_CHARACTER_NODES = {"character_literal"}
_INTEGER_NODES = {"decimal_integer_literal", "hex_integer_literal", "octal_integer_literal", "binary_integer_literal"}
_FLOAT_NODES = {"decimal_floating_point_literal", "hex_floating_point_literal"}
_LITERAL_CATEGORIES = {
    **{kind: "string_literal" for kind in _STRING_NODES},
    **{kind: "character_literal" for kind in _CHARACTER_NODES},
    **{kind: "integer_literal" for kind in _INTEGER_NODES},
    **{kind: "floating_point_literal" for kind in _FLOAT_NODES},
    "true": "boolean_literal", "false": "boolean_literal", "null_literal": "null_literal",
}
_OPERATORS = {
    "+", "-", "*", "/", "%", "<", ">", "<=", ">=", "==", "!=",
    "&&", "||", "!", "~", "&", "|", "^", "<<", ">>", ">>>",
    "=", "+=", "-=", "*=", "/=", "%=", "&=", "|=", "^=", "<<=", ">>=", ">>>=",
    "++", "--", "?",
}


def _feature_type(node: Node) -> str | None:
    """Return the projected node label, or None when the CST node is excluded."""
    if node.type in _COMMENTS or node.type in {"string_fragment", "multiline_string_fragment"}:
        return None
    if node.type in _LITERAL_CATEGORIES:
        return _LITERAL_CATEGORIES[node.type]
    if node.type in _IDENTIFIERS:
        return node.type
    if node.is_named:
        return node.type
    if node.type in _OPERATORS:
        return f"operator:{node.type}"
    return None


def _project(tree: Tree):
    """Iteratively collect retained nodes and direct retained CST edges."""
    nodes: Counter[str] = Counter()
    edges: Counter[tuple[str, str, str]] = Counter()
    stack = [tree.root_node]
    while stack:
        node = stack.pop()
        label = _feature_type(node)
        if label is not None:
            nodes[label] += 1
            # Literal nodes are atomic: their delimiters/fragments and internal
            # punctuation are not projected and do not generate edges.
            if node.type in _LITERAL_CATEGORIES:
                continue
        # Push original children regardless of whether this node is retained;
        # edge accounting below connects only direct retained parent/child.
        children = node.children
        stack.extend(reversed(children))
        if label is not None:
            for index, child in enumerate(children):
                child_label = _feature_type(child)
                if child_label is not None:
                    role = node.field_name_for_child(index) or ""
                    edges[(label, role, child_label)] += 1
    return nodes, edges


def ast_node_counts(tree: Tree) -> Counter[str]:
    """Count retained AST-like structural labels in a parsed Java CST."""
    return _project(tree)[0]


def ast_edge_counts(tree: Tree) -> Counter[tuple[str, str, str]]:
    """Count direct retained edges as (parent label, field role, child label)."""
    return _project(tree)[1]


def ast_feature_counts(tree: Tree) -> tuple[Counter[str], Counter[tuple[str, str, str]]]:
    """Return node and edge counters from one projection traversal."""
    return _project(tree)


@dataclass(frozen=True, slots=True)
class ASTSimilarityResult:
    """Independent node-frequency and direct-edge-frequency cosine scores."""

    node_count_a: int
    node_count_b: int
    edge_count_a: int
    edge_count_b: int
    node_cosine_similarity: float
    edge_cosine_similarity: float


def compare_java_ast(source_a: str, source_b: str) -> ASTSimilarityResult:
    """Compare projected Java structure, parsing each input once."""
    tree_a = parse_java(source_a)
    tree_b = parse_java(source_b)
    nodes_a, edges_a = _project(tree_a)
    nodes_b, edges_b = _project(tree_b)
    return ASTSimilarityResult(
        node_count_a=sum(nodes_a.values()),
        node_count_b=sum(nodes_b.values()),
        edge_count_a=sum(edges_a.values()),
        edge_count_b=sum(edges_b.values()),
        node_cosine_similarity=cosine_similarity_counts(nodes_a, nodes_b),
        edge_cosine_similarity=cosine_similarity_counts(edges_a, edges_b),
    )
