# CodeClone Analyzer

A course project for comparing Java source code using lexical, syntax, local-clone, and conservative intraprocedural static-analysis evidence. The tool parses source; it does not compile or execute Java.

## Capabilities

- Tree-sitter Java parsing and UTF-8 byte source positions.
- LCS and token n-gram similarity with RAW, GENERIC, or CONSISTENT identifier handling.
- AST-like node and edge frequency similarities.
- Exact local contiguous token matches and token coverage.
- Scope-aware method IR and local-variable binding for a limited `int`/`boolean` subset.
- Statement CFGs, reaching definitions, def-use chains, live variables, and constant propagation.
- Independent CFG, def-use, liveness-aware def-use, raw-expression, and constant-aware expression metrics.
- File-level method matching and coverage-aware aggregation, with `TOKEN_ONLY` and conservative `SEMANTIC_ASSISTED` modes.
- Pairwise and recursive batch command-line and Streamlit workflows.

Metrics remain separate. There is no global weighted score or plagiarism verdict.

## Setup

Python 3.12 is required. From the repository root:

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-lock.txt
python -m pip install --no-deps -e .
```

The Streamlit dependency is included in the project's locked environment. If installing from project extras instead, use `python -m pip install -e '.[web]'`.

## Defaults

Programmatic `AnalysisConfig` keeps static analysis disabled and uses `TOKEN_ONLY`, preserving legacy behavior. The CLI also runs without static analysis unless `--static-analysis` is supplied. The Web UI enables static analysis and selects `SEMANTIC_ASSISTED` by default; both can be changed in the sidebar. The method matching threshold defaults to 0.50 and is a provisional engineering setting, not a validated optimum.

## CLI

Legacy pairwise and batch commands remain valid:

```sh
python -m codeclone compare examples/original/Calculator.java examples/renamed/CalculatorRenamed.java
python -m codeclone batch examples --screen --output batch-v1.json
```

Enable method-level analysis and the conservative fallback:

```sh
python -m codeclone compare A.java B.java \
  --static-analysis --matching-mode semantic-assisted \
  --method-match-threshold 0.50 --output pair-v2.json

python -m codeclone batch examples --static-analysis \
  --matching-mode semantic-assisted --output batch-v2.json
```

`--matching-mode` accepts `token-only` or `semantic-assisted`. Supplying semantic-assisted mode or a threshold without `--static-analysis` is rejected. With static analysis and JSON output, schema v2 is selected automatically. Explicit `--json-schema 2` is also supported. Schema v1 remains the default when static analysis is off; requesting static analysis with `--json-schema 1` is rejected rather than dropping evidence. Schema v2 contains method inventory, match admission metadata, independent aggregates, diagnostics, and bounded explanatory filtering/folding records. Unavailable numeric values are JSON `null`. Source text and mutable parser trees are not serialized.

The CLI's other controls include `--normalization`, `--normalize-literals`, `--ngram-size`, `--min-tokens`, batch `--screen`/`--screen-threshold`, and the `--max-*` resource settings. Run `python -m codeclone --help`, `python -m codeclone compare --help`, or `python -m codeclone batch --help` for the complete option list.

## Streamlit Web UI

Start the application from the repository root:

```sh
.venv/bin/python -m streamlit run app.py
```

The Pairwise page accepts two UTF-8 Java uploads, pasted source, existing examples, and curated static-analysis demonstrations. It presents lexical analysis, syntax analysis, local clone regions, method matching and seven independent static metrics. Selected methods expose retained CFG, reaching-definition, def-use, liveness, constant-propagation, and solver details. No analysis is rerun to open those details.

The Batch page supports multiple uploads or the example dataset. Exhaustive comparison is the default. Optional n-gram screening can omit pairs, which therefore have no full semantic result; use exhaustive mode when evaluating semantic-assisted discovery. Prepared file and method artifacts are retained for detail inspection within the analysis result.

JSON download uses schema v2 while the UI's static analysis setting is on, and schema v1 when it is off. Inputs/configuration changes hide stale results. Uploads use generated internal names, strict UTF-8 decoding, size limits, and temporary directories where needed.

## Matching and metric interpretation

`TOKEN_ONLY` preserves the token n-gram candidate gate. `SEMANTIC_ASSISTED` first selects the same token-threshold candidates, then considers unmatched supported methods only when their typed constant-aware return features match and conservative signature, control-flow, read validity, and non-throwing checks pass. Fallback admission never changes the actual token score. The staged greedy matching is deterministic but not globally optimal.

Each static metric reports matched mean, evidence coverage, and coverage-adjusted file evidence separately. Matched mean averages available scores among selected method pairs; evidence coverage is the share of eligible methods represented by available pairs; file evidence combines both over the eligible method denominator. File evidence is measured evidence, not a prediction of missing similarities. N/A is distinct from a measured zero.

## Supported subset and limitations

The scalar analysis initially targets ordinary intraprocedural methods using `int` and `boolean` parameters and locals, selected expressions, assignments, branches, and basic loops. Normal control flow is modeled; Java exception edges, heap/alias effects, method-call effects, interprocedural behavior, and complete type or definite-assignment validation are not. Fields, arrays, calls, object allocation, lambdas, anonymous classes, switch, try/catch/finally, enhanced for, do/while, and labeled jumps are unsupported for complete scalar analysis. Such methods can still be inventoried and token matched when body information is available.

Frequency features can collide; equal features do not prove semantic equivalence. Similarity is not proof of plagiarism. The project does not make plagiarism judgments or claim formal clone-detection accuracy.

## Tests and checks

```sh
.venv/bin/python -m pytest -v
.venv/bin/python -m pip check
.venv/bin/python -m compileall -q src app.py
git diff --check
```

For manual browser acceptance, run the Streamlit command above, then check Pairwise constant-rewrite, dead-value, throwing-insertion, unsupported-method and JSON-download examples; change matching mode and verify stale results disappear; run the Batch example exhaustively and with screening, then open a selected pair's method detail. Automated AppTest coverage does not replace this manual browser review.
