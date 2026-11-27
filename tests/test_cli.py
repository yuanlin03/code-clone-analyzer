import json
import os
from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
PYTHON = ROOT / ".venv" / "bin" / "python"


def run_cli(*args):
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT / "src")
    return subprocess.run([str(PYTHON), "-m", "codeclone", *map(str, args)], cwd=ROOT, env=env, text=True, capture_output=True)


def test_help_and_invalid_arguments():
    result = run_cli("--help")
    assert result.returncode == 0 and "compare" in result.stdout and "batch" in result.stdout
    bad = run_cli("compare")
    assert bad.returncode == 2


def test_pairwise_success_options_json_and_no_overwrite(tmp_path):
    a, b = tmp_path / "a.java", tmp_path / "b.java"
    a.write_text("class A { int f(){return 1;} }", encoding="utf-8")
    b.write_text("class B { int g(){return 1;} }", encoding="utf-8")
    output = tmp_path / "result.json"
    result = run_cli("compare", a, b, "--normalization", "generic", "--min-tokens", "2", "--output", output)
    assert result.returncode == 0, result.stderr
    assert "LCS similarity" in result.stdout and "coverage" in result.stdout
    payload = json.loads(output.read_text())
    assert payload["schema_version"] == 1 and isinstance(payload["lcs_similarity"], float)
    before = a.read_text()
    overwrite = run_cli("compare", a, b, "--output", a)
    assert overwrite.returncode == 3 and a.read_text() == before


def test_pairwise_missing_syntax_and_resource_errors(tmp_path):
    a, b = tmp_path / "bad.java", tmp_path / "b.java"
    a.write_text("class Broken {", encoding="utf-8")
    b.write_text("class B {}", encoding="utf-8")
    syntax = run_cli("compare", a, b)
    assert syntax.returncode == 3 and "Java syntax error" in syntax.stderr
    a.write_text("class A {}", encoding="utf-8")
    missing = run_cli("compare", tmp_path / "missing.java", b)
    assert missing.returncode == 3 and "not found" in missing.stderr
    limited = run_cli("compare", a, b, "--max-source-bytes", "2")
    assert limited.returncode == 4 and "resource limit" in limited.stderr


def test_batch_exhaustive_screening_and_json(tmp_path):
    (tmp_path / "a.java").write_text("class A { int f(){return 1+2;} }", encoding="utf-8")
    (tmp_path / "b.java").write_text("class B { int g(){return 1+2;} }", encoding="utf-8")
    (tmp_path / "c.java").write_text('class C { String x(){return "hello";} }', encoding="utf-8")
    output = tmp_path / "batch.json"
    exhaustive = run_cli("batch", tmp_path, "--min-tokens", "3", "--output", output)
    assert exhaustive.returncode == 0, exhaustive.stderr
    assert "3 eligible" in exhaustive.stdout and "3 analyzed" in exhaustive.stdout
    payload = json.loads(output.read_text())
    assert payload["kind"] == "batch_analysis" and payload["statistics"]["analyzed_pair_count"] == 3
    screened = run_cli("batch", tmp_path, "--min-tokens", "3", "--screen", "--screen-threshold", "1")
    assert screened.returncode == 0
    assert "screened out" in screened.stdout


def test_cli_bad_options():
    result = run_cli("batch", ".", "--screen-threshold", "2")
    assert result.returncode == 3 and "screen_threshold" in result.stderr
