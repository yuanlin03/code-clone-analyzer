# Reproducible evaluation framework v1

This isolated framework evaluates the frozen `v1.0.0` implementation against `controlled_v1`. It does not change analyzer behavior. Its fixed config records commit `b45d04cc842702e11c2ad0697d8ad05e09bef769`, the dataset manifest SHA-256, generic identifier normalization with literal values retained, n-gram size 3, minimum local-clone length 15, matching threshold 0.50, and screening disabled.

## Commands

Run the small predeclared smoke set:

```sh
.venv/bin/python benchmarks/evaluation_v1/run_evaluation.py --smoke
.venv/bin/python benchmarks/evaluation_v1/validate_results.py benchmarks/evaluation_v1/smoke_results
.venv/bin/python benchmarks/evaluation_v1/summarize_results.py benchmarks/evaluation_v1/smoke_results
```

The full evaluation requires this explicit command and was not run during framework construction:

```sh
.venv/bin/python benchmarks/evaluation_v1/run_evaluation.py --formal
```

Formal output goes to a new timestamped `results/formal_*` directory. A nonempty output directory is never overwritten. The smoke set is fixed in `config.json`, chosen by dataset order before looking at scores: C02-P01, C03-P01, C04-P01, C05-P01, C06-P01, C09-P01, C10-P01, and C10-P09. Smoke timing uses one warmup and two repetitions; formal timing uses one warmup and five repetitions.

## Levels and configurations

Level A prepares method artifacts with the public `prepare_java_source` API, resolves the manifest-declared target method names in both actual inventories, then compares the resulting methods with `compare_semantic_methods`. The separate `method_correspondence.json` records these design-supplied method correspondences. They are experimental annotations, not matches discovered by the analyzer. Missing, duplicate, invalid, or unsupported targets remain unavailable with an explanation.

Level B calls the public unified `analyze_java_sources` API. It never forces Level A correspondences. Config A is lexical/syntactic only; B enables static analysis with `TOKEN_ONLY`; C enables static analysis with `SEMANTIC_ASSISTED`. The threshold remains 0.50. Selected method pairs, token scores, admission reason, unmatched inventory, coverage, aggregations, and diagnostics are retained.

E1 compares RAW, GENERIC, and CONSISTENT normalization on C01/C02 only. The main comparison uses GENERIC with literal preservation. E2 uses C07 and controls; E3 uses C03/C06; E4 uses C04/C09 and paired def-use deltas; E5 uses C05/C08 and paired raw/constant-aware expression deltas; E6 audits selected correspondence recovery and fallback correctness against the separate annotations; E7 treats only the 60 construction-equivalent and 30 behaviorally-different examples as a controlled behavioral discrimination task; E8 measures end-to-end and prepared comparison costs for A/B/C.

## Metrics and statistical policy

Feature scores are reported independently. There is no weighted global score. E7 reports available counts separately by label, mean, median, population standard deviation (denominator N), positive-minus-negative mean separation, ROC-AUC, and fixed-threshold 0.50 confusion metrics. ROC-AUC is the positive-negative pairwise ranking probability, with ties worth one half; it is unavailable if either class has no available scores. Precision, recall, and F1 are zero when their denominator is zero. Unavailable values remain JSON `null` and blank CSV cells with status/reason recorded. No missing value is substituted with zero.

Paired ablations use only pair IDs with both compared values available. Cross-feature AUC rows list the exact common pair IDs, so the two AUCs in a row use an identical population. Category summaries retain available counts. Matching recovery is judged using the declared method names; behavioral-difference labels do not invalidate a correct method correspondence. E4 filtering classification is tied to the source span containing the intended `unused` declaration and records the actual analyzer decision; unrelated candidates are not credited. E5 fold records come from the actual prepared semantic feature artifacts.

## Runtime methodology

Runtime uses `time.perf_counter_ns()`. Complete measurements include the configured public API's preparation and comparison; prepared comparison times `compare_prepared_sources` after both sources have already been prepared. File I/O, dataset validation, javac, serialization, and plotting are outside timed blocks. Every pair uses the same A/B/C configs; their order rotates deterministically by pair index. Raw repetition timings are kept in `runtime_results.csv`, medians in the same file, and paired per-pair ratios relative to A in metadata. Environment and Python details are recorded. Runtime is sensitive to host load; smoke timing is only a pipeline check.

## Outputs and reproducibility

`run_metadata.json` identifies data hash, code commit, environment, config, pair IDs and repetitions. `pair_results.jsonl` is the detailed per-pair record. CSV files provide pair, method, matching, filtering, folding, runtime, category, def-use and expression ablations, per-pair constant interpretation, matching, common-subset, and discrimination views; `failures.json` preserves failed cases. The E5 interpretation rule marks score increases on C08 as collision risk and reports all such cases, while C05 increases require recorded fold evidence for the equivalent-rewrite description. JSON uses schema version 1, deterministic dataset ordering, and rejects NaN/Infinity. CSV numeric unavailable values are empty with corresponding metric status columns. Run the validator before using any output.

The included formal run was produced from the frozen checkout with the same Python environment and unchanged `controlled_v1` manifest and source files. Reproduction requires explicitly running the formal command above and writes a new timestamped result directory. The framework uses only existing project dependencies and Python standard-library facilities.

## Dataset and interpretation limits

Behavioral labels describe constructed relationships for these examples. They are not universal code-clone labels. Syntactic or feature similarity is not proof of behavioral equivalence, plagiarism, authorship, or intent. These synthetic examples are deliberately controlled and cannot establish real-world clone detection accuracy or represent all Java programs. The analyzer supports a bounded scalar Java subset; unsupported syntax, parse-invalid input, valid empty evidence, resource limits, and unmatched methods must remain distinct. Formal evaluation has not been run as part of framework preparation.
