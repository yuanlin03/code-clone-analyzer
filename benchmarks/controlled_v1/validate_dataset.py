#!/usr/bin/env python3
"""Validate controlled_v1 artifacts without calculating similarity metrics."""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parent
EXPECTED_COMMIT = "b45d04cc842702e11c2ad0697d8ad05e09bef769"
CATEGORIES = tuple(f"C{i:02d}" for i in range(1, 11))
RELATIONSHIPS = {"equivalent_by_construction", "behaviorally_different", "unspecified", "not_applicable"}
SUPPORT = {"supported_scalar", "unsupported_method", "valid_empty_evidence", "invalid_java"}
REQUIRED = (
    "pair_id", "category", "source_a", "source_b", "family_id",
    "method_name_a", "method_name_b",
    "behavioral_relationship", "expected_analysis_support",
    "expected_analysis_support_a", "expected_analysis_support_b",
    "target_analysis_technique", "expected_feature_relationship", "transformation_description",
    "ground_truth_justification", "witness", "source_a_sha256", "source_b_sha256",
)


def fail(message: str) -> None:
    raise SystemExit(f"DATASET INVALID: {message}")


def source_path(value: str) -> Path:
    rel = PurePosixPath(value)
    if rel.is_absolute() or ".." in rel.parts or not rel.parts:
        fail(f"unsafe source path: {value!r}")
    path = (ROOT / Path(*rel.parts)).resolve()
    if ROOT.resolve() not in path.parents:
        fail(f"source path escapes dataset root: {value!r}")
    return path


def check_witness(pair: dict, classes: Path, work: Path) -> None:
    witness = pair["witness"]
    if pair["behavioral_relationship"] != "behaviorally_different":
        if witness is not None:
            fail(f"unexpected behavioral witness on {pair['pair_id']}")
        return
    if not isinstance(witness, dict) or not {"input", "expected_a", "expected_b"} <= witness.keys():
        fail(f"missing witness fields on {pair['pair_id']}")
    inputs = witness["input"]
    if not isinstance(inputs, dict) or not inputs or any(
        not isinstance(k, str) or isinstance(v, bool) or not isinstance(v, int)
        for k, v in inputs.items()
    ):
        fail(f"invalid witness input on {pair['pair_id']}")
    if set(inputs) != {"a", "b", "c"}:
        fail(f"current witness harness expects a,b,c on {pair['pair_id']}")
    harness = work / "WitnessCheck.java"
    class_a = pair["pair_id"].replace("-", "") + "A"
    class_b = pair["pair_id"].replace("-", "") + "B"
    a, b, c = (inputs[k] for k in ("a", "b", "c"))
    harness.write_text(f'''class WitnessCheck {{
  static String callA(int a,int b,int c) {{ try {{ return "RETURN:"+new {class_a}().run(a,b,c); }} catch(Throwable t) {{ return "EXCEPTION:"+t.getClass().getName(); }} }}
  static String callB(int a,int b,int c) {{ try {{ return "RETURN:"+new {class_b}().run(a,b,c); }} catch(Throwable t) {{ return "EXCEPTION:"+t.getClass().getName(); }} }}
  public static void main(String[] args) {{ System.out.println(callA({a},{b},{c})); System.out.println(callB({a},{b},{c})); }}
}}
''', encoding="utf-8")
    subprocess.run(["javac", "-cp", str(classes), "-d", str(classes), str(harness)],
                   check=True, capture_output=True, text=True)
    output = subprocess.run(["java", "-cp", str(classes), "WitnessCheck"],
                            check=True, capture_output=True, text=True).stdout.splitlines()

    def rendered(expected):
        if isinstance(expected, dict) and set(expected) == {"return"}:
            return f"RETURN:{expected['return']}"
        if isinstance(expected, dict) and set(expected) == {"exception"}:
            return f"EXCEPTION:{expected['exception']}"
        if isinstance(expected, int) and not isinstance(expected, bool):
            return f"RETURN:{expected}"
        fail(f"invalid expected witness result on {pair['pair_id']}: {expected!r}")

    expected = [rendered(witness["expected_a"]), rendered(witness["expected_b"])]
    if output != expected:
        fail(f"witness mismatch on {pair['pair_id']}: expected {expected}, observed {output}")


def main() -> int:
    manifest_path = ROOT / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("dataset_version") != "controlled_v1":
        fail("dataset version mismatch")
    if manifest.get("frozen_release_commit") != EXPECTED_COMMIT:
        fail("frozen release commit mismatch")
    pairs = manifest.get("pairs")
    if not isinstance(pairs, list) or len(pairs) != 100 or manifest.get("pair_count") != 100:
        fail("expected exactly 100 manifest pairs")
    if [(p.get("category"), p.get("pair_id")) for p in pairs] != sorted(
        (p.get("category"), p.get("pair_id")) for p in pairs
    ):
        fail("manifest pairs are not deterministically ordered")
    if manifest.get("categories") != list(CATEGORIES):
        fail("category order mismatch")
    pair_ids = [p.get("pair_id") for p in pairs]
    if len(set(pair_ids)) != 100:
        fail("pair IDs are not unique")
    category_counts = Counter(p["category"] for p in pairs)
    if category_counts != Counter({c: 10 for c in CATEGORIES}):
        fail(f"category counts mismatch: {dict(category_counts)}")

    seen_hash_pairs = set()
    source_files = set()
    family_ids = set()
    support_counts = Counter()
    relationship_counts = Counter()
    parseable_sources: list[Path] = []
    for pair in pairs:
        missing = [key for key in REQUIRED if key not in pair]
        if missing:
            fail(f"{pair.get('pair_id')}: missing annotations {missing}")
        if pair["behavioral_relationship"] not in RELATIONSHIPS:
            fail(f"{pair['pair_id']}: invalid behavioral relationship")
        if pair["expected_analysis_support"] not in {
            "supported_scalar", "unsupported_method", "valid_empty_evidence",
            "invalid_java", "mixed_supported_unsupported",
        }:
            fail(f"{pair['pair_id']}: invalid pair support annotation")
        for side in ("a", "b"):
            if pair[f"expected_analysis_support_{side}"] not in SUPPORT:
                fail(f"{pair['pair_id']}: invalid side support annotation")
            expected_parse = "invalid_java" if pair[f"expected_analysis_support_{side}"] == "invalid_java" else "parseable"
            if pair[f"expected_support_{side}"] != expected_parse:
                fail(f"{pair['pair_id']}: support and parseability annotations disagree")
        side_support = (pair["expected_analysis_support_a"], pair["expected_analysis_support_b"])
        if "invalid_java" in side_support:
            expected_pair_support = "invalid_java"
        elif side_support == ("valid_empty_evidence", "valid_empty_evidence"):
            expected_pair_support = "valid_empty_evidence"
        elif side_support == ("supported_scalar", "supported_scalar"):
            expected_pair_support = "supported_scalar"
        elif side_support == ("unsupported_method", "unsupported_method"):
            expected_pair_support = "unsupported_method"
        else:
            expected_pair_support = "mixed_supported_unsupported"
        if pair["expected_analysis_support"] != expected_pair_support:
            fail(f"{pair['pair_id']}: pair and side support annotations disagree")
        for key in ("target_analysis_technique", "expected_feature_relationship",
                    "transformation_description", "ground_truth_justification"):
            if not isinstance(pair[key], str) or not pair[key].strip():
                fail(f"{pair['pair_id']}: empty annotation {key}")
        relation = pair["behavioral_relationship"]
        if relation == "behaviorally_different" and not isinstance(pair["witness"], dict):
            fail(f"{pair['pair_id']}: different behavior lacks a witness")
        if relation in {"unspecified", "not_applicable"} and pair["witness"] is not None:
            fail(f"{pair['pair_id']}: unspecified/non-applicable relation must not claim witness output")
        relationship_counts[relation] += 1
        family_ids.add(pair["family_id"])

        hashes = []
        paths = []
        for side in ("a", "b"):
            rel = pair[f"source_{side}"]
            if rel in source_files:
                fail(f"source file reused across pair records: {rel}")
            source_files.add(rel)
            path = source_path(rel)
            if not path.is_file():
                fail(f"missing source file: {rel}")
            data = path.read_bytes()
            try:
                text = data.decode("utf-8", errors="strict")
            except UnicodeDecodeError:
                fail(f"source is not UTF-8: {rel}")
            digest = hashlib.sha256(data).hexdigest()
            if digest != pair[f"source_{side}_sha256"]:
                fail(f"hash mismatch: {rel}")
            hashes.append(digest)
            paths.append((path, text))
        hash_key = tuple(sorted(hashes))
        if hash_key in seen_hash_pairs:
            fail(f"duplicate ordered/unordered source pair: {pair['pair_id']}")
        seen_hash_pairs.add(hash_key)

        for idx, side in enumerate(("a", "b")):
            path, text = paths[idx]
            expected = pair[f"expected_analysis_support_{side}"]
            support_counts[expected] += 1
            parse_expected = expected != "invalid_java"
            try:
                from codeclone.parser import JavaSyntaxError, parse_java
                tree = parse_java(text)
                parsed = True
            except JavaSyntaxError:
                parsed = False
                tree = None
            if parsed != parse_expected:
                fail(f"Tree-sitter syntax result differs from annotation: {pair['pair_id']} side {side}")
            if parsed:
                parseable_sources.append(path)
                from codeclone.binding import extract_methods
                methods = extract_methods(tree, text)
                target_name = pair[f"method_name_{side}"]
                targets = [method for method in methods if method.name == target_name]
                if len(targets) != 1:
                    fail(f"expected one {target_name} method in {pair['pair_id']} side {side}, got {len(targets)}")
                method = targets[0]
                observed = "supported_scalar" if method.status == "analyzable" else "unsupported_method"
                if expected == "valid_empty_evidence":
                    if observed != "supported_scalar" or method.return_type != "void" or method.body is None or method.body.statements:
                        fail(f"valid empty evidence mismatch: {pair['pair_id']} side {side}")
                elif observed != expected:
                    fail(f"analysis support mismatch {pair['pair_id']} side {side}: {expected} vs {observed}")

    if len(source_files) != 200:
        fail(f"expected 200 unique source paths, got {len(source_files)}")
    if not family_ids:
        fail("no base family IDs")

    # The CSV is a deterministic annotation projection, not a second source of truth.
    import csv
    with (ROOT / "pairs.csv").open(encoding="utf-8", newline="") as handle:
        csv_rows = list(csv.DictReader(handle))
    if len(csv_rows) != 100 or [row["pair_id"] for row in csv_rows] != pair_ids:
        fail("pairs.csv is missing rows or differs in ordering")
    for row, pair in zip(csv_rows, pairs):
        for key, value in row.items():
            observed = json.loads(value) if key == "witness" else value
            if observed != pair[key]:
                fail(f"pairs.csv differs from manifest at {pair['pair_id']} field {key}")

    javac = shutil.which("javac")
    witness_count = sum(p["behavioral_relationship"] == "behaviorally_different" for p in pairs)
    if javac:
        with tempfile.TemporaryDirectory(prefix="controlled-v1-") as temp:
            work = Path(temp)
            classes = work / "classes"
            classes.mkdir()
            try:
                subprocess.run([javac, "-d", str(classes), *(str(p) for p in parseable_sources)],
                               check=True, capture_output=True, text=True)
            except subprocess.CalledProcessError as error:
                fail(f"javac rejected valid annotated sources:\n{error.stderr}")
            for pair in pairs:
                if pair["behavioral_relationship"] == "behaviorally_different":
                    check_witness(pair, classes, work)
        print(f"javac: available; compiled {len(parseable_sources)} parseable sources; validated {witness_count} behavioral witnesses")
    else:
        print("javac: unavailable; Java compilation and runtime witnesses were not verified")
    print(f"pairs: {len(pairs)}; source files: {len(source_files)}; families: {len(family_ids)}")
    print("categories:", json.dumps(dict(sorted(category_counts.items()))) )
    print("behavioral relationships:", json.dumps(dict(sorted(relationship_counts.items()))) )
    print("support sides:", json.dumps(dict(sorted(support_counts.items()))) )
    print("dataset validation: PASS; no similarity scores were calculated")
    return 0


if __name__ == "__main__":
    sys.exit(main())
