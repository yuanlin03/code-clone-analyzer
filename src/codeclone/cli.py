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
from .semantic_file_analysis import MethodMatchingMode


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
    parser.add_argument("--static-analysis", action="store_true",
                        help="enable method-level static analysis and semantic metrics")
    parser.add_argument("--matching-mode", choices=["token-only", "semantic-assisted"],
                        default="token-only")
    parser.add_argument("--method-match-threshold", type=float, default=None,
                        help="method token-match threshold (default: 0.50)")
    parser.add_argument("--json-schema", choices=["1", "2"], default=None,
                        help="JSON schema version; static analysis defaults to schema 2")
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
    threshold = 0.50 if args.method_match_threshold is None else args.method_match_threshold
    return AnalysisConfig(
        normalization, args.ngram_size, args.min_tokens, limits,
        enable_static_analysis=args.static_analysis,
        method_matching_threshold=threshold,
        method_matching_mode=MethodMatchingMode(
            "semantic_assisted" if args.matching_mode == "semantic-assisted" else "token_only"),
    )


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


def _json_value(value):
    if hasattr(value, "value"):
        return value.value
    if isinstance(value, dict) or hasattr(value, "items"):
        return {str(key): _json_value(item) for key, item in sorted(value.items(), key=lambda pair: repr(pair[0]))}
    if isinstance(value, (tuple, list, set, frozenset)):
        return [_json_value(item) for item in value]
    if hasattr(value, "__dataclass_fields__"):
        return {key: _json_value(getattr(value, key)) for key in value.__dataclass_fields__}
    return value


def _evidence_payload(evidence):
    if evidence is None:
        return {"status": "unavailable", "score": None, "reason": "evidence not produced"}
    return {"status": evidence.status.value, "score": evidence.score, "reason": evidence.reason}


def _bounded_records(values, limit: int = 100):
    values = tuple(values)
    return {"records": [_json_value(item) for item in values[:limit]],
            "total_count": len(values), "truncated": len(values) > limit}


def _static_payload(static):
    if static is None:
        return {"status": "disabled", "diagnostics": []}
    metrics = {
        key: {
            "matched_mean": value.matched_mean,
            "evidence_coverage": value.evidence_coverage,
            "file_evidence_score": value.file_evidence_score,
            "available_pair_count": value.available_pair_count,
            "eligible_method_denominator": value.eligible_method_denominator,
            "score_sum": value.score_sum,
        }
        for key, value in sorted(static.metrics.items())
    }
    selected = []
    for pair in static.selected_pairs:
        sem = pair.semantic_comparison
        selected.append({
            "method_a": _json_value(pair.method_a),
            "method_b": _json_value(pair.method_b),
            "token_score": pair.matching_score,
            "admission_reason": pair.admission_reason.value,
            "fallback_eligible": pair.fallback_eligible,
            "fallback_evidence": pair.fallback_evidence,
            "metrics": {name: _evidence_payload(getattr(sem, name, None)) for name in (
                "cfg_node_similarity", "cfg_edge_similarity", "cfg_similarity",
                "def_use_similarity", "liveness_aware_def_use_similarity",
                "raw_expression_similarity", "constant_aware_expression_similarity")},
            "filtering": {
                "a": _bounded_records(sem.liveness_aware_features_a.candidate_explanations if sem.liveness_aware_features_a else ()),
                "b": _bounded_records(sem.liveness_aware_features_b.candidate_explanations if sem.liveness_aware_features_b else ()),
            },
            "folding": {
                "a": _bounded_records(sem.constant_aware_features_a.folds if sem.constant_aware_features_a else ()),
                "b": _bounded_records(sem.constant_aware_features_b.folds if sem.constant_aware_features_b else ()),
            },
        })
    admissions = {}
    rejections = {}
    for candidate in static.candidate_scores:
        reason = candidate.admission_reason.value
        admissions[reason] = admissions.get(reason, 0) + 1
        if candidate.rejection_reason:
            rejection = candidate.rejection_reason
            rejections[rejection] = rejections.get(rejection, 0) + 1
    return {
        "status": static.status.value,
        "matching_mode": static.matching_mode.value,
        "matching_threshold": None,
        "method_coverage": {
            "a": _json_value(static.source_a), "b": _json_value(static.source_b),
            "directional_a": static.coverage_a, "directional_b": static.coverage_b,
            "symmetric": static.symmetric_coverage,
        },
        "admission_counts": admissions,
        "rejection_reason_counts": rejections,
        "selected_pairs": selected,
        "unmatched_a": [_json_value(item) for item in static.unmatched_a],
        "unmatched_b": [_json_value(item) for item in static.unmatched_b],
        "metrics": metrics,
        "diagnostics": list(static.diagnostics),
    }


def _pair_payload_v2(result, config: AnalysisConfig):
    payload = _pair_payload(result)
    payload["schema_version"] = 2
    payload["configuration"] = {
        "static_analysis": config.enable_static_analysis,
        "method_matching_mode": config.method_matching_mode.value,
        "method_matching_threshold": config.method_matching_threshold,
        "normalization": config.normalization.identifier_mode.value,
        "normalize_literals": config.normalization.normalize_literals,
        "ngram_size": config.ngram_size,
        "min_clone_tokens": config.min_clone_tokens,
        "max_candidate_method_pairs": config.max_candidate_method_pairs,
        "resource_limits": {
            "max_source_bytes": config.limits.max_source_bytes,
            "max_tokens": config.limits.max_tokens,
            "max_batch_files": config.limits.max_batch_files,
            "max_dp_cells": config.limits.max_dp_cells,
            "max_matches": config.limits.max_matches,
        },
    }
    payload["static_analysis"] = _static_payload(result.static_analysis)
    if result.static_analysis is not None:
        payload["static_analysis"]["matching_threshold"] = config.method_matching_threshold
        prepared_a = result.static_analysis.prepared_a
        prepared_b = result.static_analysis.prepared_b
        if prepared_a is not None and prepared_b is not None:
            for side, prepared in (("a", prepared_a), ("b", prepared_b)):
                payload["static_analysis"].setdefault("inventories", {})[side] = [
                    {
                        "method_id": _json_value(entry.method.id),
                        "name": entry.method.name,
                        "signature": entry.method.id.signature,
                        "kind": entry.kind.value,
                        "eligible_for_matching": entry.eligible_for_matching,
                        "source_span": _json_value(entry.method.span),
                        "analysis_families": ({
                            "method": entry.semantic.status.value,
                            "liveness": entry.semantic.liveness_status.value,
                            "liveness_aware_def_use": entry.semantic.liveness_aware_status.value,
                            "constant_propagation": entry.semantic.constant_propagation_status.value,
                            "raw_expression": entry.semantic.raw_expression_status.value,
                            "constant_aware_expression": entry.semantic.constant_aware_status.value,
                        } if entry.semantic is not None else None),
                        "diagnostics": list(entry.diagnostics),
                    }
                    for entry in prepared.methods
                ]
    return payload


def _batch_payload_v2(result, config: AnalysisConfig):
    payload = _batch_payload(result)
    payload["schema_version"] = 2
    payload["configuration"] = {
        "static_analysis": config.enable_static_analysis,
        "method_matching_mode": config.method_matching_mode.value,
        "method_matching_threshold": config.method_matching_threshold,
        "normalization": config.normalization.identifier_mode.value,
        "normalize_literals": config.normalization.normalize_literals,
        "ngram_size": config.ngram_size,
        "min_clone_tokens": config.min_clone_tokens,
        "max_candidate_method_pairs": config.max_candidate_method_pairs,
        "resource_limits": {
            "max_source_bytes": config.limits.max_source_bytes,
            "max_tokens": config.limits.max_tokens,
            "max_batch_files": config.limits.max_batch_files,
            "max_dp_cells": config.limits.max_dp_cells,
            "max_matches": config.limits.max_matches,
        },
    }
    for pair_payload, pair in zip(payload["pairs"], result.pairs):
        if pair.analysis is not None:
            pair_payload["analysis"] = _pair_payload_v2(pair.analysis, config)
        elif pair.status == "screened_out":
            pair_payload["static_analysis"] = {"status": "unavailable", "reason": "pair screened out; no full comparison was run"}
    return payload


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
    if result.static_analysis is not None:
        _print_static(result.static_analysis)


def _print_static(static) -> None:
    print(f"Static analysis: {static.status.value}; matching mode {static.matching_mode.value}")
    for label, coverage in (("A", static.source_a), ("B", static.source_b)):
        print(f"  Methods {label}: {coverage.total_inventoried} inventoried, {coverage.eligible_concrete} eligible, "
              f"{coverage.supported_scalar} supported, {coverage.unsupported_concrete} unsupported, "
              f"{coverage.resource_limited} resource-limited")
    for label, prepared in (("A", static.prepared_a), ("B", static.prepared_b)):
        if prepared is None:
            continue
        for entry in prepared.methods:
            if not entry.eligible_for_matching or entry.kind.value != "supported_scalar":
                details = "; ".join(entry.diagnostics) or "excluded from ordinary method matching"
                print(f"  Inventory {label}: {entry.method.id.signature}: {entry.kind.value}: {details}")
    print(f"  Matching coverage: A {_fmt(static.coverage_a)}, B {_fmt(static.coverage_b)}, symmetric {_fmt(static.symmetric_coverage)}")
    for pair in static.selected_pairs:
        print(f"  Pair {pair.method_a.signature} <> {pair.method_b.signature}: token {pair.matching_score:.6f}; "
              f"admission {pair.admission_reason.value}; fallback eligible {pair.fallback_eligible}")
    admission_counts = {}
    rejection_counts = {}
    for candidate in static.candidate_scores:
        admission_counts[candidate.admission_reason.value] = admission_counts.get(candidate.admission_reason.value, 0) + 1
    print(f"  Candidate admission counts: {admission_counts}")
    for candidate in static.candidate_scores:
        if candidate.rejection_reason:
            rejection_counts[candidate.rejection_reason] = rejection_counts.get(candidate.rejection_reason, 0) + 1
    if rejection_counts:
        print(f"  Candidate rejection reasons: {rejection_counts}")
    if static.unmatched_a or static.unmatched_b:
        print(f"  Unmatched methods: A {[item.signature for item in static.unmatched_a]}, "
              f"B {[item.signature for item in static.unmatched_b]}")
    for name, aggregation in static.metrics.items():
        print(f"  {name}: matched mean {_fmt(aggregation.matched_mean)}, "
              f"evidence coverage {_fmt(aggregation.evidence_coverage)}, "
              f"file evidence {_fmt(aggregation.file_evidence_score)} "
              f"({aggregation.available_pair_count} available pairs)")
    for message in static.diagnostics:
        print(f"  diagnostic: {message}")


def _fmt(value):
    return "N/A" if value is None else f"{value:.6f}"


def _print_batch(result) -> None:
    print(f"Mode: {result.mode}; root: {result.root}")
    print(f"Files: discovered {result.discovered_file_count}, eligible {result.eligible_file_count}, excluded {result.excluded_file_count}")
    print(f"Pairs: {result.total_eligible_pairs} eligible, {result.analyzed_pair_count} analyzed, {result.screened_out_pair_count} screened out, {result.resource_limited_pair_count} resource-limited, {result.failed_pair_count} failed")
    for pair in result.pairs:
        if pair.analysis:
            print(f"  analyzed {pair.path_a} <> {pair.path_b}: {pair.analysis.ngram_cosine_similarity:.6f} n-gram; {len(pair.analysis.matches)} clone matches")
            if pair.analysis.static_analysis is not None:
                static = pair.analysis.static_analysis
                print(f"    static {static.status.value}; mode {static.matching_mode.value}; "
                      f"method coverage {_fmt(static.symmetric_coverage)}; "
                      f"selected pairs {len(static.selected_pairs)}")
                for name, aggregate in static.metrics.items():
                    print(f"    {name}: matched mean {_fmt(aggregate.matched_mean)}, "
                          f"coverage {_fmt(aggregate.evidence_coverage)}, "
                          f"file evidence {_fmt(aggregate.file_evidence_score)}")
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
        if not args.static_analysis and args.matching_mode != "token-only":
            parser.error("--matching-mode semantic-assisted requires --static-analysis")
        if not args.static_analysis and args.method_match_threshold is not None:
            parser.error("--method-match-threshold requires --static-analysis")
        schema_version = int(args.json_schema) if args.json_schema is not None else (2 if args.static_analysis else 1)
        if args.static_analysis and schema_version == 1:
            parser.error("--static-analysis requires --json-schema 2; schema v1 cannot represent static-analysis evidence")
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
                payload = (_pair_payload_v2(result, config) if schema_version == 2
                           else _pair_payload(result))
                _write_json(args.output, payload, (args.file_a, args.file_b))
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
            payload = (_batch_payload_v2(result, config) if schema_version == 2
                       else _batch_payload(result))
            _write_json(args.output, payload)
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
