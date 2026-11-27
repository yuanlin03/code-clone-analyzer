"""Command-line interface for pairwise and directory Java analysis."""

import argparse
from dataclasses import asdict
import json
from pathlib import Path
import sys

from .analysis import AnalysisConfig, analyze_java_sources
from .batch_analyzer import analyze_directory
from .normalization import IdentifierMode, NormalizationConfig
from .parser import JavaSyntaxError
from .resources import ResourceLimitError, ResourceLimits


EXIT_OK = 0
EXIT_ARGUMENT = 2
EXIT_INPUT = 3
EXIT_RESOURCE = 4


def _add_common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--normalization", choices=[mode.value for mode in IdentifierMode], default="generic")
    parser.add_argument("--normalize-literals", action="store_true")
    parser.add_argument("--ngram-size", type=int, default=3)
    parser.add_argument("--min-tokens", type=int, default=15)
    parser.add_argument("--max-source-bytes", type=int, default=1_048_576)
    parser.add_argument("--max-tokens", type=int, default=5_000)
    parser.add_argument("--max-batch-files", type=int, default=50)
    parser.add_argument("--max-dp-cells", type=int, default=4_000_000)
    parser.add_argument("--max-matches", type=int, default=10_000)
    parser.add_argument("--output", type=Path, help="write versioned JSON to this path (stdout remains human-readable)")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m codeclone", description="Analyze Java source similarity and local token clones.")
    commands = parser.add_subparsers(dest="command", required=True)
    compare = commands.add_parser("compare", help="compare two Java source files")
    compare.add_argument("file_a", type=Path)
    compare.add_argument("file_b", type=Path)
    _add_common(compare)
    batch = commands.add_parser("batch", help="compare Java files recursively in a directory")
    batch.add_argument("directory", type=Path)
    _add_common(batch)
    batch.add_argument("--screen", action="store_true", help="screen pairs by n-gram cosine before full analysis")
    batch.add_argument("--screen-threshold", type=float, default=0.30)
    batch.add_argument(
        "--sort-by",
        choices=["ngram_cosine_similarity", "lcs_similarity", "ast_node_cosine_similarity", "ast_edge_cosine_similarity", "coverage_a", "coverage_b"],
        default="ngram_cosine_similarity",
    )
    return parser


def _config(args) -> AnalysisConfig:
    normalization = NormalizationConfig(IdentifierMode(args.normalization), args.normalize_literals)
    limits = ResourceLimits(args.max_source_bytes, args.max_tokens, args.max_batch_files, args.max_dp_cells, args.max_matches)
    return AnalysisConfig(normalization, args.ngram_size, args.min_tokens, limits)


def _region_dict(region):
    return asdict(region)


def _pair_payload(result):
    return {
        "schema_version": 1,
        "kind": "pairwise_analysis",
        "token_count_a": result.token_count_a,
        "token_count_b": result.token_count_b,
        "lcs_length": result.lcs_length,
        "lcs_similarity": result.lcs_similarity,
        "ngram_cosine_similarity": result.ngram_cosine_similarity,
        "ast_node_cosine_similarity": result.ast_node_cosine_similarity,
        "ast_edge_cosine_similarity": result.ast_edge_cosine_similarity,
        "matches": [
            {"region_a": _region_dict(match.region_a), "region_b": _region_dict(match.region_b), "matched_tokens": match.matched_tokens}
            for match in result.matches
        ],
        "covered_tokens_a": result.covered_tokens_a,
        "covered_tokens_b": result.covered_tokens_b,
        "coverage_a": result.coverage_a,
        "coverage_b": result.coverage_b,
    }


def _batch_payload(result):
    pairs = []
    for pair in result.pairs:
        analysis = _pair_payload(pair.analysis) if pair.analysis is not None else None
        pairs.append({
            "path_a": pair.path_a,
            "path_b": pair.path_b,
            "status": pair.status,
            "screening_score": pair.screening_score,
            "message": pair.message,
            "analysis": analysis,
        })
    return {
        "schema_version": 1,
        "kind": "batch_analysis",
        "root": result.root,
        "mode": result.mode,
        "screening_threshold": result.screening_threshold,
        "sort_by": result.sort_by,
        "statistics": {
            "discovered_file_count": result.discovered_file_count,
            "eligible_file_count": result.eligible_file_count,
            "excluded_file_count": result.excluded_file_count,
            "total_eligible_pairs": result.total_eligible_pairs,
            "analyzed_pair_count": result.analyzed_pair_count,
            "screened_out_pair_count": result.screened_out_pair_count,
            "resource_limited_pair_count": result.resource_limited_pair_count,
            "failed_pair_count": result.failed_pair_count,
        },
        "files": list(result.files),
        "diagnostics": [asdict(diagnostic) for diagnostic in result.diagnostics],
        "pairs": pairs,
    }


def _write_json(path: Path, payload, input_paths=()) -> None:
    target = path.resolve()
    if any(target == Path(input_path).resolve() for input_path in input_paths):
        raise ValueError("--output must not overwrite an input Java file")
    path.write_text(json.dumps(payload, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def _print_pair(result, file_a: str, file_b: str) -> None:
    print(f"Compared: {file_a} <-> {file_b}")
    print(f"Tokens: {result.token_count_a} / {result.token_count_b}")
    print(f"LCS similarity: {result.lcs_similarity:.6f} (length {result.lcs_length})")
    print(f"N-gram cosine: {result.ngram_cosine_similarity:.6f}")
    print(f"AST node cosine: {result.ast_node_cosine_similarity:.6f}")
    print(f"AST edge cosine: {result.ast_edge_cosine_similarity:.6f}")
    print(f"Clone coverage: A {result.covered_tokens_a} tokens ({result.coverage_a:.2%}), B {result.covered_tokens_b} tokens ({result.coverage_b:.2%})")
    print(f"Maximal local clone matches: {len(result.matches)}")
    for index, match in enumerate(result.matches, 1):
        print(f"  {index}. {match.matched_tokens} tokens; lines {match.region_a.start_line}-{match.region_a.end_line} / {match.region_b.start_line}-{match.region_b.end_line}")


def _print_batch(result) -> None:
    print(f"Mode: {result.mode}; root: {result.root}")
    print(f"Files: discovered {result.discovered_file_count}, eligible {result.eligible_file_count}, excluded {result.excluded_file_count}")
    print(f"Pairs: {result.total_eligible_pairs} eligible, {result.analyzed_pair_count} analyzed, {result.screened_out_pair_count} screened out, {result.resource_limited_pair_count} resource-limited, {result.failed_pair_count} failed")
    for pair in result.pairs:
        if pair.analysis:
            print(f"  analyzed {pair.path_a} <> {pair.path_b}: {pair.analysis.ngram_cosine_similarity:.6f} n-gram; {len(pair.analysis.matches)} clone matches")
        elif pair.status == "screened_out":
            print(f"  screened_out {pair.path_a} <> {pair.path_b}: {pair.screening_score:.6f} n-gram")
        else:
            print(f"  {pair.status} {pair.path_a} <> {pair.path_b}: {pair.message}")
    for diagnostic in result.diagnostics:
        print(f"  excluded {diagnostic.path}: {diagnostic.status}: {diagnostic.message}")


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        config = _config(args)
        if args.command == "compare":
            for path in (args.file_a, args.file_b):
                if not path.is_file():
                    raise FileNotFoundError(f"input file not found: {path}")
                size = path.stat().st_size
                if size > config.limits.max_source_bytes:
                    raise ResourceLimitError(
                        f"source size {size} bytes exceeds max_source_bytes ({config.limits.max_source_bytes})"
                    )
            with args.file_a.open("r", encoding="utf-8", errors="strict", newline="") as handle:
                source_a = handle.read()
            with args.file_b.open("r", encoding="utf-8", errors="strict", newline="") as handle:
                source_b = handle.read()
            result = analyze_java_sources(source_a, source_b, config)
            _print_pair(result, str(args.file_a), str(args.file_b))
            if args.output:
                _write_json(args.output, _pair_payload(result), (args.file_a, args.file_b))
            return EXIT_OK

        result = analyze_directory(
            args.directory,
            config,
            screen=args.screen,
            screen_threshold=args.screen_threshold,
            sort_by=args.sort_by,
        )
        _print_batch(result)
        if args.output:
            _write_json(args.output, _batch_payload(result))
        return EXIT_OK
    except ResourceLimitError as exc:
        print(f"resource limit: {exc}", file=sys.stderr)
        return EXIT_RESOURCE
    except JavaSyntaxError as exc:
        print(f"Java syntax error: {exc}", file=sys.stderr)
        return EXIT_INPUT
    except (OSError, UnicodeError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_INPUT


if __name__ == "__main__":
    raise SystemExit(main())
