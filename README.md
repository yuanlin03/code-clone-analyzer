# CodeClone Analyzer

A lightweight Java source code clone detection tool. Phases 1–4 provide Java syntax parsing, source-positioned token extraction, configurable lexical token normalization, pairwise token and AST-like structural metrics, and exact local contiguous token clone detection.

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
- Exact maximal contiguous token clone detection with source regions and coverage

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

Local clone detection defaults to generic identifier normalization:

```python
from codeclone.clone_detector import detect_java_clones, extract_source_fragment

result = detect_java_clones("class A { void f(){ work(); } }", "class B { void g(){ work(); } }", min_tokens=3)
for match in result.matches:
    print(match.matched_tokens, extract_source_fragment("class A { void f(){ work(); } }", match.region_a))
print(result.coverage_a, result.coverage_b)
```

## Planned Features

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

Phase 4: Parsing, tokenization, pairwise token and AST-like structural similarity, and exact local contiguous clone detection.
Approximate local alignment, Winnowing, AST subtree matching, batch comparison, and semantic analysis are not implemented.
