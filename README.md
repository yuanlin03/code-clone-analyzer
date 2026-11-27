# CodeClone Analyzer

A lightweight Java source code clone detection tool. Phases 1–3 provide Java syntax parsing, source-positioned token extraction, configurable lexical token normalization, independent pairwise token metrics, and lightweight AST-like structural frequency metrics.

## Implemented Features

- Java syntax parsing with Tree-sitter Java
- Token extraction with UTF-8 byte positions
- Raw, generic, and consistent identifier normalization
- Optional literal category normalization
- Exact LCS token similarity
- Token n-gram cosine similarity
- Pairwise Java source comparison
- AST-like node-type frequency cosine similarity
- AST-like parent-child edge frequency cosine similarity

## Example

```python
from codeclone.analyzer import compare_java_sources
from codeclone.normalization import IdentifierMode, NormalizationConfig

config = NormalizationConfig(identifier_mode=IdentifierMode.CONSISTENT)
result = compare_java_sources(
    "class A { int f(int x) { return x; } }",
    "class B { int g(int y) { return y; } }",
    config,
)
print(result.lcs_similarity, result.ngram_cosine_similarity)
```

AST comparison reports independent node and edge scores:

```python
from codeclone.ast_analyzer import compare_java_ast

structure = compare_java_ast("class A {}", "class B {}")
print(structure.node_cosine_similarity, structure.edge_cosine_similarity)
```

## Planned Features

- Local clone detection
- Batch comparison
- CLI and Web interfaces

## Environment

- Python 3.12
- Tree-sitter 0.25
- Tree-sitter Java 0.23
- Pytest
- Streamlit

## Setup

    python3 -m venv .venv
    source .venv/bin/activate
    python -m pip install -r requirements-lock.txt
    python -m pip install --no-deps -e .

## Testing

    python -m pytest

## Development Status

Phase 3: Parsing, tokenization, pairwise token similarity, and lightweight AST-like structural similarity.
Tree edit distance, semantic analysis, and clone detection workflows are not implemented yet.
