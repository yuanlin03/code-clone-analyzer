"""Deterministic recursive pairwise analysis of Java source directories."""

import os
from dataclasses import dataclass, field, replace
from itertools import combinations
from pathlib import Path
from types import MappingProxyType
from typing import Mapping
from typing import Literal

from .analysis import AnalysisConfig, PairAnalysisResult, PreparedJavaSource, compare_prepared_sources, prepare_java_source
from .parser import JavaSyntaxError
from .resources import ResourceLimitError
from .similarity import ngram_cosine_similarity

PairStatus = Literal["analyzed", "screened_out", "resource_limit", "analysis_error"]
SortMetric = Literal[
    "ngram_cosine_similarity", "lcs_similarity", "ast_node_cosine_similarity",
    "ast_edge_cosine_similarity", "coverage_a", "coverage_b",
]


@dataclass(frozen=True, slots=True)
class FileDiagnostic:
    path: str
    status: str
    message: str


@dataclass(frozen=True, slots=True)
class BatchPairResult:
    path_a: str
    path_b: str
    status: PairStatus
    analysis: PairAnalysisResult | None = None
    screening_score: float | None = None
    message: str | None = None


@dataclass(frozen=True, slots=True)
class BatchAnalysisResult:
    root: str
    discovered_file_count: int
    eligible_file_count: int
    excluded_file_count: int
    total_eligible_pairs: int
    analyzed_pair_count: int
    screened_out_pair_count: int
    resource_limited_pair_count: int
    failed_pair_count: int
    files: tuple[str, ...]
    diagnostics: tuple[FileDiagnostic, ...]
    pairs: tuple[BatchPairResult, ...]
    mode: str
    screening_threshold: float | None
    sort_by: str
    prepared_sources: Mapping[str, PreparedJavaSource] = field(
        default_factory=lambda: MappingProxyType({}))


def _discover(root: Path) -> list[Path]:
    found: list[Path] = []
    for directory, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = sorted(name for name in dirnames if not (Path(directory) / name).is_symlink())
        for name in sorted(filenames):
            path = Path(directory) / name
            if path.suffix == ".java":
                found.append(path)
    return sorted(found, key=lambda path: path.relative_to(root).as_posix())


def analyze_directory(
    directory: str | Path,
    config: AnalysisConfig | None = None,
    *,
    screen: bool = False,
    screen_threshold: float = 0.30,
    min_tokens: int | None = None,
    sort_by: SortMetric = "ngram_cosine_similarity",
) -> BatchAnalysisResult:
    """Analyze unordered Java file pairs, with optional n-gram candidate screening."""
    if config is None:
        config = AnalysisConfig()
    if not 0.0 <= screen_threshold <= 1.0:
        raise ValueError("screen_threshold must be in [0.0, 1.0]")
    valid_sort = {
        "ngram_cosine_similarity", "lcs_similarity", "ast_node_cosine_similarity",
        "ast_edge_cosine_similarity", "coverage_a", "coverage_b",
    }
    if sort_by not in valid_sort:
        raise ValueError(f"sort_by must be one of: {', '.join(sorted(valid_sort))}")
    if min_tokens is None:
        min_tokens = config.min_clone_tokens
    if isinstance(min_tokens, bool) or not isinstance(min_tokens, int) or min_tokens <= 0:
        raise ValueError("min_tokens must be a positive integer")
    effective_config = replace(config, min_clone_tokens=min_tokens)

    root = Path(directory).resolve()
    if not root.is_dir():
        raise ValueError(f"not a directory: {directory}")
    discovered = _discover(root)
    diagnostics: list[FileDiagnostic] = []
    prepared: dict[str, PreparedJavaSource] = {}
    for index, path in enumerate(discovered):
        relative = path.relative_to(root).as_posix()
        if index >= effective_config.limits.max_batch_files:
            diagnostics.append(FileDiagnostic(relative, "resource_limit", "max_batch_files limit exceeded"))
            continue
        # Reject file symlinks, including links that point outside the root.
        if path.is_symlink():
            diagnostics.append(FileDiagnostic(relative, "excluded", "symbolic-link files are not processed"))
            continue
        try:
            resolved = path.resolve(strict=True)
            resolved.relative_to(root)
            size = path.stat().st_size
            if size > effective_config.limits.max_source_bytes:
                diagnostics.append(FileDiagnostic(
                    relative,
                    "resource_limit",
                    f"source size {size} bytes exceeds max_source_bytes ({effective_config.limits.max_source_bytes})",
                ))
                continue
            with path.open("r", encoding="utf-8", errors="strict", newline="") as handle:
                source = handle.read()
        except (OSError, UnicodeError, ValueError) as exc:
            diagnostics.append(FileDiagnostic(relative, "unreadable", str(exc)))
            continue
        try:
            item = prepare_java_source(source, effective_config)
        except ResourceLimitError as exc:
            diagnostics.append(FileDiagnostic(relative, "resource_limit", str(exc)))
            continue
        except JavaSyntaxError as exc:
            diagnostics.append(FileDiagnostic(relative, "invalid_java", str(exc)))
            continue
        if item.token_count == 0:
            diagnostics.append(FileDiagnostic(relative, "empty_source", "source contains no Java tokens"))
            continue
        if item.token_count < min_tokens:
            diagnostics.append(FileDiagnostic(relative, "insufficient_tokens", f"{item.token_count} tokens; minimum is {min_tokens}"))
            continue
        prepared[relative] = item

    paths = tuple(sorted(prepared))
    pairs: list[BatchPairResult] = []
    for path_a, path_b in combinations(paths, 2):
        a, b = prepared[path_a], prepared[path_b]
        score = None
        if screen:
            score = ngram_cosine_similarity(a.normalized_tokens, b.normalized_tokens, effective_config.ngram_size)
            if score < screen_threshold:
                pairs.append(BatchPairResult(path_a, path_b, "screened_out", screening_score=score))
                continue
        try:
            result = compare_prepared_sources(a, b)
        except ResourceLimitError as exc:
            pairs.append(BatchPairResult(path_a, path_b, "resource_limit", screening_score=score, message=str(exc)))
        except Exception as exc:
            pairs.append(BatchPairResult(path_a, path_b, "analysis_error", screening_score=score, message=f"{type(exc).__name__}: {exc}"))
        else:
            pairs.append(BatchPairResult(path_a, path_b, "analyzed", result, score))

    def pair_key(pair: BatchPairResult):
        if pair.status == "analyzed" and pair.analysis is not None:
            metric = getattr(pair.analysis, sort_by)
            return (0, -metric, pair.path_a, pair.path_b)
        return (1, 0.0, pair.path_a, pair.path_b)

    pairs.sort(key=pair_key)
    analyzed_count = sum(pair.status == "analyzed" for pair in pairs)
    screened_count = sum(pair.status == "screened_out" for pair in pairs)
    limited_count = sum(pair.status == "resource_limit" for pair in pairs)
    failed_count = sum(pair.status == "analysis_error" for pair in pairs)
    return BatchAnalysisResult(
        root=root.as_posix(),
        discovered_file_count=len(discovered),
        eligible_file_count=len(paths),
        excluded_file_count=len(diagnostics),
        total_eligible_pairs=len(paths) * (len(paths) - 1) // 2,
        analyzed_pair_count=analyzed_count,
        screened_out_pair_count=screened_count,
        resource_limited_pair_count=limited_count,
        failed_pair_count=failed_count,
        files=paths,
        diagnostics=tuple(sorted(diagnostics, key=lambda record: record.path)),
        pairs=tuple(pairs),
        mode="screening" if screen else "exhaustive",
        screening_threshold=screen_threshold if screen else None,
        sort_by=sort_by,
        prepared_sources=(MappingProxyType(dict(prepared))
                         if effective_config.enable_static_analysis else MappingProxyType({})),
    )
