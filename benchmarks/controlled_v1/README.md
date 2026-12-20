# Controlled Java Clone Evidence Dataset v1

This dataset contains 100 explicitly annotated synthetic Java source pairs, 10 in each category C01–C10. It is pinned to implementation release `v1.0.0` at commit `b45d04cc842702e11c2ad0697d8ad05e09bef769`. Every source has a deterministic name under `sources/`, UTF-8 encoding, and a SHA-256 digest in `manifest.json`. `pairs.csv` is a tabular view of the same pair annotations. `validate_dataset.py` checks the artifacts without calculating similarity scores.

## Construction method and ground truth

Cases were written from multiple small scalar algorithm families (arithmetic combinations, integer predicates, accumulator loops, bitwise expressions, and data-dependence patterns). Each pair has a deterministic family ID naming its source-template lineage; IDs are unique in this version, so no case reuse is implied. Supported examples use the documented Java `int`/`boolean` method subset when their purpose permits. C10 intentionally includes unsupported but valid constructs, a valid empty-evidence method, and one explicitly invalid source.

Behavioral labels describe only the stated pair relationship:

- `equivalent_by_construction`: a narrowly justified source transformation preserves the method result for Java int32 behavior.
- `behaviorally_different`: the manifest supplies a concrete input and expected output or exception for each side.
- `unspecified`: valid syntax is present, but no behavioral claim is made, typically because one side uses unsupported constructs.
- `not_applicable`: syntax is intentionally invalid, so no Java program behavior is assigned.

These annotations were authored from source transformations and direct arithmetic reasoning, not from analyzer scores. Witness cases are validation examples, not evidence of general equivalence. The analyzer’s supported/unsupported status is recorded independently for A and B; valid empty evidence is distinguished from unsupported analysis.

## Categories

| Category | Construction |
|---|---|
| C01 | Exact method copies and whitespace/comment-only changes. |
| C02 | Consistent class, method, parameter, and local renaming with bindings preserved. |
| C03 | Independent, nonthrowing scalar computations reordered without changing operand order. |
| C04 | Unused pure scalar computations inserted, with several expression shapes. |
| C05 | Java int32-safe local constant propagation and constant subexpression rewrites. |
| C06 | Similar syntax with changed producer-use relationships or operand ordering; witnesses distinguish outputs. |
| C07 | Supported branch predicate/structure and while/basic-for structure changes, justified as equivalent. |
| C08 | Meaningful constants changed while retaining similar expression/control structure; witnesses distinguish outputs. |
| C09 | Dead division/remainder computations inserted; zero-divisor witnesses distinguish normal return from `ArithmeticException`. |
| C10 | Fields, arrays, calls, switch, do/while, mixed support, valid empty evidence, and intentionally invalid Java. |

## Intended questions

The set can support controlled qualitative questions about which lexical, AST-like, CFG, reaching-definition/def-use, liveness, and constant-aware evidence families respond to these transformations; whether unsupported and valid-empty cases are represented separately; and whether witness behavior agrees with the declared differences. This phase constructs the dataset only. It does not run or report similarity evaluation.

## Limitations

These are small synthetic examples designed to isolate transformations. Reuse among families and repeated constructs can bias any later result. The data does not represent the scale, style, language-feature mix, obfuscation, or authorship patterns of real repositories. It is not representative of all real-world Java programs. Clone evidence is not behavioral equivalence, and neither clone evidence nor a high similarity value establishes plagiarism. No plagiarism labels or formal accuracy claims are provided.

## Validation

From the repository root, run:

```sh
.venv/bin/python benchmarks/controlled_v1/validate_dataset.py
```

The validator verifies pair counts, annotations, relative paths, hashes, duplicates, syntax, analyzer support classifications, and supplied witnesses. If `javac` is present, it compiles parse-valid source files in a temporary directory and executes only the declared witness harnesses. It never invokes clone comparison or reads similarity scores.
