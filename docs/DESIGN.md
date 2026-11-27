# Phase 1 Design

## Architecture

`parser.py` parses UTF-8 encoded Java source with the installed Tree-sitter Java grammar. `tokenizer.py` walks that syntax tree, skipping comment subtrees and collecting significant leaves; complete string, character, and numeric literal nodes are atomic. `normalization.py` maps each token to one comparison string without changing its source token. No analyzed source is executed or compiled.

## Public interfaces

- `parse_java(source: str) -> Tree`
- `tokenize_java(source: str) -> list[Token]`
- `NormalizationConfig(identifier_mode=IdentifierMode.RAW, normalize_literals=False)`
- `normalize_tokens(tokens: list[Token], config: NormalizationConfig) -> list[str]`
- `JavaSyntaxError`: syntax error reported by Tree-sitter

## Tokens and positions

`Token` is an immutable dataclass with kind, source text, half-open UTF-8 byte range, and start/end line and column. Lines are one-based; columns are zero-based UTF-8 byte offsets. End positions are exclusive, so the end identifies the position immediately after the final token byte. Tree-sitter's byte columns preserve multibyte character offsets and CRLF line boundaries.

## Normalization

`RAW` preserves identifier spelling. `GENERIC` maps identifier and type identifier tokens to `<ID>`. `CONSISTENT` maps each distinct spelling to `<ID_0>`, `<ID_1>`, etc. in first-occurrence order; the map resets for every call. This is lexical name normalization and does not resolve scopes, declarations, or shadowing.

Literal normalization is off by default. When enabled, integer forms map to `<INTEGER>`, floating forms to `<FLOAT>`, strings to `<STRING>`, and characters to `<CHARACTER>`. Reserved angle-bracket placeholders distinguish normalized values from preserved Java token text. The output remains one-to-one with source tokens for highlighting.

## Syntax errors and limitations

Any Tree-sitter `ERROR` or missing node raises `JavaSyntaxError` with the offending byte location. Successful parsing establishes syntactic acceptance by this grammar only, not Java semantic validity, type correctness, or successful compilation. Lexical consistency is spelling-based. Similarity scoring, AST comparison, clone matching, batch analysis, CLI, and Web UI are planned for later phases and are not implemented here.
