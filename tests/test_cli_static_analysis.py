import json
import os
from pathlib import Path
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[1]
PYTHON = ROOT / ".venv" / "bin" / "python"


def run_cli(*args):
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT / "src")
    return subprocess.run([str(PYTHON), "-m", "codeclone", *map(str, args)], cwd=ROOT,
                          env=env, text=True, capture_output=True)


def files(tmp_path, a, b):
    left, right = tmp_path / "a.java", tmp_path / "b.java"
    left.write_text(a, encoding="utf-8")
    right.write_text(b, encoding="utf-8")
    return left, right


def test_legacy_invocation_and_schema_v1_payload_remain_unchanged(tmp_path):
    left, right = files(tmp_path, "class A { int f(){return 1;} }", "class B { int g(){return 1;} }")
    output = tmp_path / "legacy.json"
    result = run_cli("compare", left, right, "--output", output)
    assert result.returncode == 0, result.stderr
    payload = json.loads(output.read_text())
    assert payload["schema_version"] == 1
    assert "static_analysis" not in payload
    assert "Static analysis:" not in result.stdout


def test_static_analysis_defaults_to_schema_v2_and_prints_independent_metrics(tmp_path):
    left, right = files(tmp_path, "class A { int f(int x){return x+1;} }",
                         "class B { int g(int p){return p+1;} }")
    output = tmp_path / "static.json"
    result = run_cli("compare", left, right, "--static-analysis", "--output", output)
    assert result.returncode == 0, result.stderr
    assert "Static analysis: available" in result.stdout
    assert "cfg_node_similarity" in result.stdout
    payload = json.loads(output.read_text())
    assert payload["schema_version"] == 2
    assert payload["configuration"]["static_analysis"] is True
    assert len(payload["static_analysis"]["metrics"]) == 7
    assert payload["static_analysis"]["inventories"]["a"][0]["signature"] == "f(int)->int"


def test_semantic_assisted_cli_shows_fallback_and_preserves_token_score(tmp_path):
    left, right = files(tmp_path,
        "class A { int f(int x){int a=2;int b=3;return x+a*b;} }",
        "class B { int g(int x){return x+6;} }")
    output = tmp_path / "fallback.json"
    result = run_cli("compare", left, right, "--static-analysis", "--matching-mode",
                     "semantic-assisted", "--method-match-threshold", "0.50", "--output", output)
    assert result.returncode == 0, result.stderr
    assert "constant_aware_fallback" in result.stdout
    payload = json.loads(output.read_text())
    pair, = payload["static_analysis"]["selected_pairs"]
    assert pair["admission_reason"] == "constant_aware_fallback"
    assert pair["token_score"] == pytest.approx(0.1025978352)
    assert pair["metrics"]["constant_aware_expression_similarity"]["score"] == 1.0


def test_schema_v1_rejects_requested_static_analysis_and_invalid_mode_pairing(tmp_path):
    left, right = files(tmp_path, "class A {}", "class B {}")
    v1 = run_cli("compare", left, right, "--static-analysis", "--json-schema", "1")
    assert v1.returncode == 2 and "requires --json-schema 2" in v1.stderr
    bad_mode = run_cli("compare", left, right, "--matching-mode", "semantic-assisted")
    assert bad_mode.returncode == 2 and "requires --static-analysis" in bad_mode.stderr


def test_threshold_validation_is_clear(tmp_path):
    left, right = files(tmp_path, "class A {}", "class B {}")
    result = run_cli("compare", left, right, "--static-analysis", "--method-match-threshold", "1.5")
    assert result.returncode == 3 and "method_matching_threshold" in result.stderr


def test_schema_v2_preserves_unavailable_as_null_and_unsupported_inventory(tmp_path):
    left, right = files(tmp_path,
        "class A { int f(int x){return this.value+x;} }",
        "class B { int g(int x){return x+1;} }")
    output = tmp_path / "unsupported.json"
    result = run_cli("compare", left, right, "--static-analysis", "--json-schema", "2",
                     "--method-match-threshold", "0.01", "--output", output)
    assert result.returncode == 0, result.stderr
    payload = json.loads(output.read_text())
    inventory = payload["static_analysis"]["inventories"]["a"]
    assert inventory[0]["kind"] == "unsupported_concrete"
    assert inventory[0]["diagnostics"]
    assert payload["static_analysis"]["metrics"]["cfg_similarity"]["matched_mean"] is None


def test_batch_static_analysis_schema_v2_and_screening_status(tmp_path):
    (tmp_path / "a.java").write_text("class A { int f(){return 1;} }", encoding="utf-8")
    (tmp_path / "b.java").write_text("class B { int g(){return 1;} }", encoding="utf-8")
    output = tmp_path / "batch.json"
    result = run_cli("batch", tmp_path, "--static-analysis", "--matching-mode", "semantic-assisted",
                     "--min-tokens", "1", "--output", output)
    assert result.returncode == 0, result.stderr
    payload = json.loads(output.read_text())
    assert payload["schema_version"] == 2
    assert payload["pairs"][0]["analysis"]["static_analysis"]["matching_mode"] == "semantic_assisted"


def test_batch_cli_prints_static_metrics(tmp_path):
    (tmp_path / "a.java").write_text("class A { int f(){return 1;} }", encoding="utf-8")
    (tmp_path / "b.java").write_text("class B { int g(){return 1;} }", encoding="utf-8")
    result = run_cli("batch", tmp_path, "--static-analysis", "--min-tokens", "1")
    assert result.returncode == 0, result.stderr
    assert "static available" in result.stdout
    assert "constant_aware_expression_similarity" in result.stdout
