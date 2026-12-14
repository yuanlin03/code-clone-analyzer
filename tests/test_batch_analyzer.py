import json

import pytest

from codeclone.analysis import AnalysisConfig
import codeclone.batch_analyzer as batch_module
from codeclone.batch_analyzer import analyze_directory
from codeclone.cli import _batch_payload
from codeclone.normalization import IdentifierMode, NormalizationConfig
from codeclone.resources import ResourceLimits


JAVA = "class A { int f(int x){ int y=x+1; return y*2; } }"


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def fixture_dir(tmp_path):
    write(tmp_path / "z.java", JAVA)
    write(tmp_path / "nested" / "b.java", JAVA.replace("class A", "class B"))
    write(tmp_path / "a.java", JAVA.replace("+1", "+9"))
    write(tmp_path / "ignore.txt", JAVA)
    write(tmp_path / "empty.java", "// only\n/* comment */")
    write(tmp_path / "invalid.java", "class Broken {")
    (tmp_path / "bad_utf8.java").write_bytes(b"class A { \xff }")
    return tmp_path


def test_recursive_order_exclusions_pair_accounting_and_exhaustive(tmp_path):
    result = analyze_directory(fixture_dir(tmp_path), AnalysisConfig(min_clone_tokens=5))
    assert result.files == ("a.java", "nested/b.java", "z.java")
    assert result.discovered_file_count == 6
    assert result.eligible_file_count == 3
    assert result.excluded_file_count == 3
    assert result.total_eligible_pairs == 3
    assert result.analyzed_pair_count == 3
    assert result.screened_out_pair_count == result.resource_limited_pair_count == result.failed_pair_count == 0
    assert result.analyzed_pair_count + result.screened_out_pair_count + result.resource_limited_pair_count + result.failed_pair_count == result.total_eligible_pairs
    assert [d.status for d in result.diagnostics] == ["unreadable", "empty_source", "invalid_java"]


def test_screening_threshold_and_pair_statuses(tmp_path):
    root = tmp_path
    write(root / "a.java", JAVA)
    write(root / "b.java", JAVA.replace("+1", "+2"))
    write(root / "c.java", "class C { String text(){return \"hello\";} }")
    exhaustive = analyze_directory(root, AnalysisConfig(min_clone_tokens=3), screen=False)
    target_score = next(p.analysis.ngram_cosine_similarity for p in exhaustive.pairs if {p.path_a, p.path_b} == {"a.java", "b.java"})
    boundary = analyze_directory(root, AnalysisConfig(min_clone_tokens=3), screen=True, screen_threshold=target_score)
    assert all(p.status != "screened_out" for p in boundary.pairs if {p.path_a, p.path_b} == {"a.java", "b.java"})
    screened = analyze_directory(root, AnalysisConfig(min_clone_tokens=3), screen=True, screen_threshold=1.0)
    assert screened.screened_out_pair_count + screened.analyzed_pair_count == screened.total_eligible_pairs
    assert screened.screened_out_pair_count > 0
    assert screened.analyzed_pair_count + screened.screened_out_pair_count + screened.resource_limited_pair_count + screened.failed_pair_count == screened.total_eligible_pairs


def test_rank_stability_and_pair_uniqueness(tmp_path):
    for name in ("a", "b", "c"):
        write(tmp_path / f"{name}.java", JAVA)
    result = analyze_directory(tmp_path, AnalysisConfig(min_clone_tokens=3))
    assert [(p.path_a, p.path_b) for p in result.pairs] == [("a.java", "b.java"), ("a.java", "c.java"), ("b.java", "c.java")]
    assert len({(p.path_a, p.path_b) for p in result.pairs}) == 3
    assert all(p.path_a != p.path_b for p in result.pairs)


def test_batch_prepares_each_eligible_source_once(tmp_path, monkeypatch):
    for name in ("a", "b", "c"):
        write(tmp_path / f"{name}.java", JAVA)
    calls = []
    original = batch_module.prepare_java_source

    def counted(source, config):
        calls.append(source)
        return original(source, config)

    monkeypatch.setattr(batch_module, "prepare_java_source", counted)
    result = analyze_directory(tmp_path, AnalysisConfig(min_clone_tokens=3))
    assert result.eligible_file_count == len(calls) == 3


def test_static_batch_retains_prepared_artifacts_for_detail_reuse(tmp_path):
    write(tmp_path / "a.java", JAVA)
    write(tmp_path / "b.java", JAVA.replace("class A", "class B"))
    config = AnalysisConfig(min_clone_tokens=1, enable_static_analysis=True)
    result = analyze_directory(tmp_path, config)
    assert set(result.prepared_sources) == {"a.java", "b.java"}
    analyzed_pair = next(pair for pair in result.pairs if pair.analysis is not None)
    static = analyzed_pair.analysis.static_analysis
    assert static.prepared_a is result.prepared_sources["a.java"].static_analysis
    assert static.prepared_b is result.prepared_sources["b.java"].static_analysis
    assert all(entry.semantic is not None for prepared in result.prepared_sources.values()
               for entry in prepared.static_analysis.methods if entry.eligible_for_matching)


def test_resource_limited_files_pairs_and_batch_cap(tmp_path):
    write(tmp_path / "a.java", JAVA)
    write(tmp_path / "b.java", JAVA)
    limits = ResourceLimits(max_source_bytes=1_000_000, max_tokens=5_000, max_batch_files=50, max_dp_cells=10, max_matches=10_000)
    pairs = analyze_directory(tmp_path, AnalysisConfig(min_clone_tokens=3, limits=limits))
    assert pairs.resource_limited_pair_count == 1
    assert pairs.pairs[0].status == "resource_limit"
    limits = ResourceLimits(max_batch_files=1)
    capped = analyze_directory(tmp_path, AnalysisConfig(min_clone_tokens=3, limits=limits))
    assert capped.eligible_file_count == 1 and capped.excluded_file_count == 1
    assert capped.diagnostics[0].status == "resource_limit"


def test_source_byte_limit_is_an_explicit_file_diagnostic(tmp_path):
    write(tmp_path / "large.java", JAVA)
    cfg = AnalysisConfig(min_clone_tokens=3, limits=ResourceLimits(max_source_bytes=10))
    result = analyze_directory(tmp_path, cfg)
    assert result.discovered_file_count == 1
    assert result.eligible_file_count == 0
    assert result.excluded_file_count == 1
    assert result.diagnostics[0].status == "resource_limit"


def test_symlinks_not_followed_or_processed_outside_root(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    write(outside / "outside.java", JAVA)
    root = tmp_path / "root"
    root.mkdir()
    write(root / "inside.java", JAVA)
    (root / "linked.java").symlink_to(outside / "outside.java")
    (root / "linked_dir").symlink_to(outside, target_is_directory=True)
    result = analyze_directory(root, AnalysisConfig(min_clone_tokens=2))
    assert result.files == ("inside.java",)
    assert result.discovered_file_count == 2
    assert result.eligible_file_count == 1
    assert result.diagnostics[0].status == "excluded"


def test_batch_file_reads_preserve_crlf_bytes(tmp_path):
    raw = b"class A {\r\n int f(){ return 1; }\r\n}"
    (tmp_path / "a.java").write_bytes(raw)
    (tmp_path / "b.java").write_bytes(raw)
    result = analyze_directory(tmp_path, AnalysisConfig(min_clone_tokens=3))
    assert result.analyzed_pair_count == 1
    assert result.pairs[0].analysis.matches[0].region_a.end_byte == len(raw)


def test_json_batch_schema_numeric_and_null_values(tmp_path):
    write(tmp_path / "a.java", JAVA)
    write(tmp_path / "b.java", "class B { String f(){return \"x\";} }")
    result = analyze_directory(tmp_path, AnalysisConfig(min_clone_tokens=3), screen=True, screen_threshold=1.0)
    payload = json.loads(json.dumps(_batch_payload(result), allow_nan=False))
    assert payload["schema_version"] == 1
    assert isinstance(payload["statistics"]["total_eligible_pairs"], int)
    screened = next(pair for pair in payload["pairs"] if pair["status"] == "screened_out")
    assert screened["analysis"] is None
