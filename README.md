# CodeClone Analyzer

A lightweight Java source code clone detection tool. Phase 1 provides Java syntax parsing, source-positioned token extraction, and configurable lexical token normalization.

## Implemented Features

- Java syntax parsing with Tree-sitter Java
- Token extraction with UTF-8 byte positions
- Raw, generic, and consistent identifier normalization
- Optional literal category normalization

## Planned Features

- Token-based similarity analysis
- AST-based structural similarity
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

Phase 1: Parsing, tokenization, and normalization.
Similarity and clone analysis features are not implemented yet.
