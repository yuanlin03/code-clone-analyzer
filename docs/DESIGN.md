# Phase 1 and Phase 2 Design

## Architecture

`parser.py` parses UTF-8 encoded Java source with the installed Tree-sitter Java grammar. `tokenizer.py` walks that syntax tree, skipping comment subtrees and collecting significant leaves; complete string, character, and numeric literal nodes are atomic. `normalization.py` maps each token to one comparison string without changing its source token. `similarity.py` implements exact LCS and token n-gram cosine metrics. `analyzer.py` composes the Phase 1 token pipeline with both independent pairwise metrics. No analyzed source is executed or compiled.

## Public interfaces

- `parse_java(source: str) -> Tree`
- `tokenize_java(source: str) -> list[Token]`
- `NormalizationConfig(identifier_mode=IdentifierMode.RAW, normalize_literals=False)`
- `normalize_tokens(tokens: list[Token], config: NormalizationConfig) -> list[str]`
- `JavaSyntaxError`: syntax error reported by Tree-sitter
- `lcs_length(a: Sequence[str], b: Sequence[str]) -> int`
- `lcs_similarity(a: Sequence[str], b: Sequence[str]) -> float`
- `ngram_counts(tokens: Sequence[str], n: int = 3) -> Counter[tuple[str, ...]]`
- `ngram_cosine_similarity(a: Sequence[str], b: Sequence[str], n: int = 3) -> float`
- `compare_java_sources(source_a, source_b, config, ngram_size=3) -> TokenSimilarityResult`

## Tokens and positions

`Token` is an immutable dataclass with kind, source text, half-open UTF-8 byte range, and start/end line and column. Lines are one-based; columns are zero-based UTF-8 byte offsets. End positions are exclusive, so the end identifies the position immediately after the final token byte. Tree-sitter's byte columns preserve multibyte character offsets and CRLF line boundaries.

## Normalization

`RAW` preserves identifier spelling. `GENERIC` maps identifier and type identifier tokens to `<ID>`. `CONSISTENT` maps each distinct spelling to `<ID_0>`, `<ID_1>`, etc. in first-occurrence order; the map resets for every call. This is lexical name normalization and does not resolve scopes, declarations, or shadowing.

Literal normalization is off by default. When enabled, integer forms map to `<INTEGER>`, floating forms to `<FLOAT>`, strings to `<STRING>`, and characters to `<CHARACTER>`. Reserved angle-bracket placeholders distinguish normalized values from preserved Java token text. The output remains one-to-one with source tokens for highlighting.

## Syntax errors and limitations

Any Tree-sitter `ERROR` or missing node raises `JavaSyntaxError` with the offending byte location. Successful parsing establishes syntactic acceptance by this grammar only, not Java semantic validity, type correctness, or successful compilation. Lexical consistency is spelling-based. Similarity scoring, AST comparison, clone matching, batch analysis, CLI, and Web UI are planned for later phases and are not implemented here.

## Phase 2 similarity algorithms

LCS uses exact dynamic programming. For sequences of lengths `m` and `k`, it takes O(mk) time and O(min(m, k)) auxiliary space using two rolling rows. Its score is `2 * LCS(a, b) / (len(a) + len(b))`, with two empty sequences scoring 1 and exactly one empty sequence scoring 0.

N-gram extraction counts overlapping contiguous windows of size `n` in a `Counter` keyed by tuples, avoiding ambiguous token concatenation. Nonpositive `n` raises `ValueError`; sequences shorter than `n` produce no features. Cosine similarity treats counts as feature weights and computes `dot(a,b) / (||a|| * ||b||)`. Counting costs O(L) time and feature storage for O(L) windows; cosine is linear in the distinct feature counts. Both original sequences empty score 1; exactly one empty scores 0. If both sequences are nonempty but have no features, equal sequences score 1 and unequal sequences score 0 (a short-sequence fallback, not ordinary cosine); if only one feature vector is empty, the score is 0.

`compare_java_sources` tokenizes each input once, normalizes each independently, and returns both metric values and token counts in immutable `TokenSimilarityResult`. It computes the LCS length once for both the length and normalized score. The metrics are reported independently and do not imply plagiarism or semantic equivalence. Results remain sensitive to tokenization and normalization choices; no AST structure, scope resolution, local clone regions, or batch-level analysis is included.
