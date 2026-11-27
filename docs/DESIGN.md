# Phase 1 through Phase 5 Design

## Architecture

`parser.py` parses UTF-8 encoded Java source with the installed Tree-sitter Java grammar. Tree-sitter produces a concrete syntax tree (CST), including punctuation and literal internals; it is not a semantic compiler AST. `tokenizer.py` walks that CST, skipping comments and collecting significant leaves. `normalization.py` maps each token to one comparison string without changing its source token. `similarity.py` implements exact LCS and token n-gram cosine metrics. `analyzer.py` retains the original pairwise token API. `ast_analyzer.py` projects the CST into an AST-like structural frequency model. `clone_detector.py` finds exact maximal contiguous local matches and maps them to source regions. `analysis.py` prepares each source once and integrates the existing algorithms. `batch_analyzer.py` discovers files deterministically and compares unordered pairs. `cli.py` exposes pairwise and batch workflows. No analyzed source is executed or compiled.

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
- `ast_node_counts(tree: Tree) -> Counter[str]`
- `ast_edge_counts(tree: Tree) -> Counter[tuple[str, str, str]]`
- `compare_java_ast(source_a: str, source_b: str) -> ASTSimilarityResult`
- `find_token_matches(a: Sequence[str], b: Sequence[str], min_tokens: int = 15) -> list[TokenMatch]`
- `detect_java_clones(source_a, source_b, config=None, min_tokens=15) -> CloneDetectionResult`
- `extract_source_fragment(source: str, region: SourceRegion) -> str`
- `prepare_java_source(source: str, config: AnalysisConfig | None = None) -> PreparedJavaSource`
- `compare_prepared_sources(a: PreparedJavaSource, b: PreparedJavaSource) -> PairAnalysisResult`
- `analyze_java_sources(source_a: str, source_b: str, config: AnalysisConfig | None = None) -> PairAnalysisResult`
- `analyze_directory(directory, config=None, screen=False, screen_threshold=0.30, min_tokens=None, sort_by=...) -> BatchAnalysisResult`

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

## Phase 3 AST-like structural projection

`ast_analyzer.py` derives a deterministic projection from the Java CST. It retains all named syntactic nodes, except comment nodes and string fragment internals. Identifier nodes are retained under their grammar categories (`identifier`, `type_identifier`), with no spelling. String, character, integer, floating-point, boolean, and null literals are retained as category labels without values; each literal node is atomic, so its children are not visited. Other named constructs, including declarations, expressions, statements, and types, retain their Tree-sitter node type.

Anonymous leaves are retained only for meaningful operators: arithmetic (`+ - * / %`), relational/equality (`< > <= >= == !=`), logical/bitwise (`&& || ! ~ & | ^`), shifts (`<< >> >>>`), assignment and compound assignment, increment/decrement, and conditional `?`. Their node labels are `operator:<spelling>`. Braces, brackets, parentheses, commas, semicolons, dots, colons, and other anonymous punctuation are excluded. Whitespace is not represented in the CST features. Comments are skipped completely.

Node features are counts of projected labels. Edge features are counts of direct original CST parent-child pairs where both endpoints are retained, represented as `(parent_label, field_role, child_label)`. The role uses Tree-sitter's child field name or the empty string when none exists. Excluded nodes are never bridged: no artificial edge is created across an excluded node. Operators with a grammar field, such as `binary_expression.operator`, have that role; other retained operator leaves use the empty role. This projection is intentionally syntactic and frequency-based, not a compiler semantic AST.

Both feature families use count-vector cosine: `dot(a,b) / (||a|| * ||b||)`. Empty/empty scores 1; exactly one empty vector scores 0; identical nonempty vectors score 1. The shared cosine implementation is O(Ua + Ub) time and O(1) extra space beyond counters, where `Ua` and `Ub` are distinct feature counts. Projection visits each CST node and parent-child relation once, so it takes O(N + E) time and O(V + F) feature storage for V visited nodes, E child relations, and F distinct features. `compare_java_ast` parses each source once and constructs both feature counters in one traversal per tree.

Frequency vectors can collide: different syntax trees may have the same node counts, and node counts can match while edge counts differ. These metrics do not establish semantic equivalence or plagiarism. They do not perform tree edit distance, control-flow or data-flow analysis, scope resolution, local clone matching, or batch analysis.

## Phase 4 local contiguous clone detection

`find_token_matches` finds exact contiguous token matches. This differs from LCS subsequence similarity: LCS can skip intervening tokens, while each local clone here is one uninterrupted range. The DP recurrence is `D[i,j] = D[i-1,j-1] + 1` when the current tokens are equal and `0` otherwise. Two rolling rows give O(mn) time and O(min(m,n)) auxiliary memory (plus output storage). The positive `min_tokens` threshold is inclusive.

A match is maximal when it cannot be extended one equal token to the left or right simultaneously in both sequences. Shorter contained matches are omitted, but distinct repeated occurrences are retained. Results sort by descending length, then ascending start index in A and B. Repetitive inputs can produce a large number of maximal occurrence pairs, so output size can be large even though DP memory stays bounded.

`detect_java_clones` tokenizes each source once and normalizes each token stream independently. Its default is `GENERIC` identifiers with literal normalization disabled; callers may pass any existing `NormalizationConfig`. Whole-file `CONSISTENT` normalization is not invariant to arbitrary insertions before a region: earlier distinct identifiers can change placeholder numbering. `GENERIC` normalization can increase false positives by treating unrelated names alike. Neither mode performs scope-aware resolution.

Each match maps its zero-based half-open token range through the first and last original `Token` objects. Byte ranges are half-open UTF-8 offsets; lines are one-based; columns are zero-based UTF-8 byte offsets; end positions are exclusive. `extract_source_fragment` slices the original UTF-8 bytes and decodes the span, retaining original whitespace and comments between the matched endpoint tokens.

Coverage is the union length of all reported half-open token intervals in each source divided by that source's token count. Overlaps are counted once; empty sources have coverage 0.0. The full returned match set contributes to coverage; the detector does not truncate results. Exact matching of normalized token text is a lexical signal only. It does not establish semantic equivalence or plagiarism and does not implement approximate local alignment, Winnowing, AST subtree matching, or batch analysis.

## Phase 5 unified and batch analysis

`AnalysisConfig` contains the existing `NormalizationConfig`, n-gram size (3), minimum clone length (15), and `ResourceLimits`. Its default normalization is GENERIC identifiers with literal normalization disabled; standalone API defaults remain unchanged. `prepare_java_source` checks UTF-8 byte size, parses once, tokenizes from that tree, checks token count, normalizes once, and computes node and edge counters in one AST projection traversal. Its frozen prepared value retains original source, tokens, normalized tokens, and immutable feature-count tuples. `compare_prepared_sources` requires equal configurations and reuses all prepared data for LCS, n-gram, structural cosine, local matches, source mapping, and coverage. It checks the pair DP budget before either quadratic calculation.

`ResourceLimits` defaults are 1,048,576 source bytes per file, 5,000 tokens per file, 50 batch files, 4,000,000 DP cells per pair, and 10,000 matches per pair. These are engineering safeguards, not tuned values. The DP budget counts both `token_count_a * token_count_b` computations (LCS and local matching). Source byte and token limits are checked during preparation. The match limit is enforced as maximal matches are generated; exceeding a limit raises `ResourceLimitError`, and no partial matches or coverage are returned. Existing standalone APIs stay unlimited by default; `find_token_matches` accepts an optional explicit match limit.

Batch discovery recursively finds `.java` files in deterministic relative-path order. Directory symlinks are not traversed; file symlinks are diagnosed and excluded, and resolved paths must remain under the requested root. Files are decoded as strict UTF-8 with newline translation disabled to preserve CRLF byte positions. Invalid, unreadable, oversized, empty/comment-only, and below-threshold files receive explicit diagnostics. Only sources with at least `min_tokens` tokens are eligible. Every unordered eligible pair appears once, with no self-comparisons. Exhaustive mode is the default. Screening mode computes n-gram cosine first and performs full analysis at scores greater than or equal to the threshold (default 0.30); unavailable screened metrics remain null. Screening can miss local clones.

Pair statuses are `analyzed`, `screened_out`, `resource_limit`, or `analysis_error`; statistics partition the eligible pair total into those statuses. Analyzed pairs sort by the selected metric (default n-gram cosine descending), then relative paths; remaining statuses follow by relative path. No score is classified as plagiarism.

The CLI is `python -m codeclone compare FILE_A FILE_B` or `python -m codeclone batch DIRECTORY`. It supports normalization, literal handling, n-gram and minimum sizes, resource limits, screening, sorting, and `--output PATH`. JSON schema version 1 has top-level `schema_version` and `kind`, numeric metric fields, and null for unavailable metrics; non-finite values are rejected. Pairwise output paths resolving to either input are refused. Exit codes are 0 success, 2 argparse usage error, 3 input/configuration/syntax error, and 4 a pairwise resource-limit error. Batch file and pair failures are returned as explicit records.

The examples directory is a small reproducible demonstration set, not a dataset for estimating real-world accuracy. Phase 5 does not include the Streamlit UI, approximate local alignment, Winnowing, AST subtree matching, or semantic analysis.
