#!/usr/bin/env python3
"""Validate generated evaluation artifacts without examining similarity values."""
import csv
import json
import math
import sys
from pathlib import Path


def walk_finite(value, where="$"):
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError(f"non-finite number at {where}")
    if isinstance(value, dict):
        for key, child in value.items(): walk_finite(child, f"{where}.{key}")
    elif isinstance(value, list):
        for i, child in enumerate(value): walk_finite(child, f"{where}[{i}]")


def validate(directory):
    directory=Path(directory)
    required=("run_metadata.json","pair_results.jsonl","pair_metrics.csv","method_metrics.csv",
              "matching_results.csv","filtering_results.csv","folding_results.csv","runtime_results.csv",
              "category_summary.csv","ablation_summary.csv","discrimination_summary.csv","common_subset_summary.csv",
              "matching_summary.csv","constant_ablation.csv","failures.json")
    missing=[name for name in required if not (directory/name).is_file()]
    if missing: raise ValueError("missing outputs: "+", ".join(missing))
    metadata=json.loads((directory/"run_metadata.json").read_text(encoding="utf-8")); walk_finite(metadata)
    pairs=[]
    for line_no,line in enumerate((directory/"pair_results.jsonl").read_text(encoding="utf-8").splitlines(),1):
        obj=json.loads(line); walk_finite(obj); pairs.append(obj)
    if len({r["pair_id"] for r in pairs}) != len(pairs): raise ValueError("duplicate pair result IDs")
    if [r["pair_id"] for r in pairs] != metadata["pair_ids"]: raise ValueError("metadata and JSONL pair ordering differs")
    with (directory/"pair_metrics.csv").open(encoding="utf-8",newline="") as f: metric_rows=list(csv.DictReader(f))
    if [r["pair_id"] for r in metric_rows] != [r["pair_id"] for r in pairs]: raise ValueError("CSV and JSON pair IDs differ")
    for csvrow,pair in zip(metric_rows,pairs):
        if csvrow["status"] != pair["status"]: raise ValueError(f"status mismatch for {pair['pair_id']}")
        for metric,value in pair.get("legacy",{}).items():
            name={"token_lcs_similarity":"lcs_similarity","token_ngram_cosine_similarity":"ngram_cosine_similarity",
                  "ast_node_similarity":"ast_node_cosine_similarity","ast_edge_similarity":"ast_edge_cosine_similarity"}.get(metric)
            if name and csvrow.get(name," ") != "" and not math.isclose(float(csvrow[name]),float(value),rel_tol=1e-12,abs_tol=1e-12):
                raise ValueError(f"legacy JSON/CSV metric mismatch for {pair['pair_id']} {name}")
        for name,value in pair.get("level_a",{}).get("metrics",{}).items():
            cell=csvrow.get(name,"")
            if value is None and cell != "": raise ValueError(f"unavailable value converted in CSV for {pair['pair_id']} {name}")
            if value is not None and (cell == "" or not math.isclose(float(cell),float(value),rel_tol=1e-12,abs_tol=1e-12)):
                raise ValueError(f"semantic JSON/CSV metric mismatch for {pair['pair_id']} {name}")
        legacy_names={"lcs_similarity":"token_lcs_similarity","ngram_cosine_similarity":"token_ngram_cosine_similarity",
                      "ast_node_cosine_similarity":"ast_node_similarity","ast_edge_cosine_similarity":"ast_edge_similarity"}
        for name,key in legacy_names.items():
            value=pair.get("legacy",{}).get(key)
            if value is not None and not 0.0 <= value <= 1.0: raise ValueError(f"metric out of range for {pair['pair_id']} {name}")
        for name,value in pair.get("level_a",{}).get("metrics",{}).items():
            if value is not None and not 0.0 <= value <= 1.0: raise ValueError(f"metric out of range for {pair['pair_id']} {name}")
    failures=json.loads((directory/"failures.json").read_text(encoding="utf-8")); walk_finite(failures)
    pair_by_id={r["pair_id"]:r for r in pairs}
    for failure in failures:
        if failure["pair_id"] not in pair_by_id or pair_by_id[failure["pair_id"]]["status"] != failure["status"]:
            raise ValueError("failure record not retained in pair results")
    for path in directory.glob("*.csv"):
        with path.open(encoding="utf-8",newline="") as f:
            for row in csv.DictReader(f):
                for key,value in row.items():
                    if value.strip() in ("NaN","Infinity","-Infinity"): raise ValueError(f"non-finite CSV value: {path.name}:{key}")
    if metadata.get("run_kind") == "smoke":
        config=json.loads((Path(__file__).resolve().parent/"config.json").read_text(encoding="utf-8"))
        if metadata["pair_ids"] != config["smoke_pair_ids"]: raise ValueError("smoke IDs differ from the predeclared list")
        for pair in pairs:
            if pair["status"] == "available":
                if set(pair.get("configurations",{})) != {"A","B","C"}: raise ValueError("smoke pair missed a configured run")
                if pair.get("level_a",{}).get("correspondence_source") != "design_supplied": raise ValueError("Level A correspondence source missing")
        if not any(x["pair_id"] == "C10-P09" and x["status"] == "invalid_input" for x in failures):
            raise ValueError("intentional invalid smoke case was not retained distinctly")
        boundary=next(x for x in pairs if x["pair_id"]=="C10-P01")
        if boundary.get("level_a",{}).get("status") != "unavailable" or "unsupported" not in boundary["level_a"].get("reason",""):
            raise ValueError("unsupported analysis is not distinguished from invalid input")
        with (directory/"matching_results.csv").open(encoding="utf-8",newline="") as f: matching=list(csv.DictReader(f))
        if not {"B","C"}.issubset({x["configuration"] for x in matching}): raise ValueError("both end-to-end matching modes were not run")
        with (directory/"runtime_results.csv").open(encoding="utf-8",newline="") as f: runtimes=list(csv.DictReader(f))
        if not {"A","B","C"}.issubset({x["configuration"] for x in runtimes}): raise ValueError("runtime configurations are incomplete")
        with (directory/"filtering_results.csv").open(encoding="utf-8",newline="") as f: filtering=list(csv.DictReader(f))
        if not any(x["pair_id"] == "C04-P01" and x["classification"] == "eligible_pure_dead_filtered" for x in filtering):
            raise ValueError("pure dead inserted computation decision missing")
        if not any(x["pair_id"] == "C09-P01" and x["classification"] == "potentially_throwing_retained" for x in filtering):
            raise ValueError("potentially throwing inserted computation decision missing")
        with (directory/"folding_results.csv").open(encoding="utf-8",newline="") as f: folding=list(csv.DictReader(f))
        if not any(x["pair_id"] == "C05-P01" for x in folding): raise ValueError("constant-folding smoke evidence missing")
        with (directory/"constant_ablation.csv").open(encoding="utf-8",newline="") as f: const_rows=list(csv.DictReader(f))
        if not any(x["pair_id"]=="C05-P01" for x in const_rows): raise ValueError("per-pair constant ablation missing")
    return {"pair_count":len(pairs),"failure_count":len(failures),"schema_version":metadata.get("schema_version"),"valid":True}


if __name__ == "__main__":
    if len(sys.argv)!=2: raise SystemExit("usage: validate_results.py RESULT_DIRECTORY")
    print(json.dumps(validate(sys.argv[1])))
