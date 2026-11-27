# CodeClone Analyzer

A lightweight Java source code clone detection tool
based on token sequences and abstract syntax trees.

## Planned Features

- Java source code parsing
- Token extraction and normalization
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

Phase 0: Environment setup.
Analysis features are not implemented yet.
