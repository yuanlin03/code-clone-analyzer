#!/usr/bin/env python3
"""Run predeclared smoke or formal evaluation (formal requires --formal)."""
import argparse
import csv
import hashlib
import json
import os
import platform
import re
import statistics
import sys
import time
from collections import Counter, defaultdict
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from codeclone.analysis import AnalysisConfig, analyze_java_sources, compare_prepared_sources, prepare_java_source
from codeclone.normalization import IdentifierMode, NormalizationConfig
from codeclone.semantic_file_analysis import MethodMatchingMode
from codeclone.semantic_features import EvidenceStatus
from stats import classification, common_subset, describe, paired_deltas, roc_auc, runtime_ratio

BASE = Path(__file__).resolve().parent
DATA = ROOT / "benchmarks/controlled_v1"
METRICS = ("lcs_similarity", "ngram_cosine_similarity", "ast_node_cosine_similarity",
           "ast_edge_cosine_similarity", "cfg_node_similarity", "cfg_edge_similarity",
           "cfg_similarity", "def_use_similarity", "liveness_aware_def_use_similarity",
           "raw_expression_similarity", "constant_aware_expression_similarity")
SEMANTIC = METRICS[4:]


def safe(value):
    if value is None or isinstance(value, (str, int, float, bool)):
        if isinstance(value, float) and (value != value or abs(value) == float("inf")):
            return None
        return value
    if isinstance(value, dict):
        return {str(k): safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [safe(v) for v in value]
    if hasattr(value, "value"):
        return safe(value.value)
    if hasattr(value, "__dataclass_fields__"):
        return safe(asdict(value))
    return str(value)


def config(name, mode="GENERIC", static=None):
    fixed = json.loads((BASE / "config.json").read_text())["fixed"]
    modes = {"RAW": IdentifierMode.RAW, "GENERIC": IdentifierMode.GENERIC,
             "CONSISTENT": IdentifierMode.CONSISTENT}
    row = json.loads((BASE / "config.json").read_text())["configurations"][name]
    return AnalysisConfig(normalization=NormalizationConfig(modes[mode], False),
                          ngram_size=fixed["ngram_size"],
                          min_clone_tokens=fixed["minimum_local_clone_tokens"],
                          enable_static_analysis=row["static_analysis"] if static is None else static,
                          method_matching_threshold=fixed["method_matching_threshold"],
                          method_matching_mode=MethodMatchingMode[row["matching_mode"]])


def load_pairs():
    manifest = json.loads((DATA / "manifest.json").read_text(encoding="utf-8"))
    return manifest, manifest["pairs"]


def file_source(rel):
    return (DATA / rel).read_text(encoding="utf-8")


def method_name(method):
    return method.id.signature.split("(", 1)[0]


def resolve_method(prepared, declared_name):
    if prepared is None:
        return None, "source preparation unavailable"
    matches = [m for m in prepared.methods if method_name(m.method) == declared_name]
    if len(matches) != 1:
        return None, "declared method name is missing or ambiguous in method inventory"
    entry = matches[0]
    if entry.semantic is None:
        return None, "declared method has no prepared semantic artifact"
    if entry.semantic.status is not EvidenceStatus.AVAILABLE:
        return None, f"declared method semantic status is {entry.semantic.status.value}"
    return entry.semantic, None


def evidence(item):
    return {"score": item.score, "status": item.status.value,
            "reason": item.reason, "available": item.score is not None}


def one_level_a(row, pa, pb):
    a, ra = resolve_method(pa, row.get("method_name_a"))
    b, rb = resolve_method(pb, row.get("method_name_b"))
    out = {"correspondence_source": "design_supplied", "method_name_a": row.get("method_name_a"),
           "method_name_b": row.get("method_name_b"), "status": "available", "reason": None,
           "method_id_a": None, "method_id_b": None, "metrics": {}, "evidence": {}}
    if ra or rb:
        out.update(status="unavailable", reason="; ".join(x for x in (ra, rb) if x))
        return out
    out["method_id_a"], out["method_id_b"] = safe(a.method_id), safe(b.method_id)
    from codeclone.semantic_analyzer import compare_semantic_methods
    comparison = compare_semantic_methods(a, b)
    fields = {"cfg_node_similarity": comparison.cfg_node_similarity,
              "cfg_edge_similarity": comparison.cfg_edge_similarity,
              "cfg_similarity": comparison.cfg_similarity,
              "def_use_similarity": comparison.def_use_similarity,
              "liveness_aware_def_use_similarity": comparison.liveness_aware_def_use_similarity,
              "raw_expression_similarity": comparison.raw_expression_similarity,
              "constant_aware_expression_similarity": comparison.constant_aware_expression_similarity}
    out["evidence"] = {k: evidence(v) for k, v in fields.items() if v is not None}
    out["metrics"] = {k: v.score for k, v in fields.items() if v is not None}
    for side, method in (("a", a), ("b", b)):
        out[f"method_status_{side}"] = method.status.value
        out[f"diagnostics_{side}"] = list(method.diagnostics)
        out[f"solver_{side}"] = solver_stats(method)
        out[f"filtering_{side}"] = safe(method.liveness_aware_features.candidate_explanations) if method.liveness_aware_features else []
        out[f"folding_{side}"] = safe(method.constant_aware_expression_features.folds) if method.constant_aware_expression_features else []
    return out


def solver_stats(method):
    out = {}
    for key in ("cfg", "reaching_definitions", "def_use", "liveness", "constant_propagation"):
        obj = getattr(method, key, None)
        if obj is not None:
            data = {}
            for attr in ("converged", "iterations", "iteration_count", "status", "diagnostics"):
                if hasattr(obj, attr):
                    data[attr] = safe(getattr(obj, attr))
            out[key] = data
    return out


def level_b(result, expected_a=None, expected_b=None):
    comp = result.static_analysis
    if comp is None:
        return None
    selected = []
    for p in comp.selected_pairs:
        name_a = p.method_a.signature.split("(",1)[0]
        name_b = p.method_b.signature.split("(",1)[0]
        corresponds = name_a == expected_a and name_b == expected_b
        selected.append({"method_a": safe(p.method_a), "method_b": safe(p.method_b),
                         "token_score": p.matching_score, "admission_reason": p.admission_reason.value,
                         "corresponds_to_design_pair": corresponds,
                         "fallback_eligible": p.fallback_eligible, "fallback_evidence": p.fallback_evidence,
                         "semantic_metrics": {k: evidence(getattr(p.semantic_comparison, k))
                                              for k in SEMANTIC if getattr(p.semantic_comparison, k, None) is not None}})
    metrics={}
    for key,value in comp.metrics.items():
        item=safe(value)
        item["status"]="available" if value.available_pair_count else "unavailable"
        item["reason"]=None if value.available_pair_count else "no selected pair had available evidence for this metric"
        metrics[key]=item
    return {"status": comp.status.value, "matching_mode": comp.matching_mode.value,
            "selected_pairs": selected, "unmatched_a": safe(comp.unmatched_a),
            "unmatched_b": safe(comp.unmatched_b), "coverage_a": comp.coverage_a,
            "coverage_b": comp.coverage_b, "symmetric_coverage": comp.symmetric_coverage,
            "inventory_a": safe(comp.source_a), "inventory_b": safe(comp.source_b),
            "metrics": metrics,
            "candidate_scores": safe(comp.candidate_scores), "diagnostics": list(comp.diagnostics)}


def legacy_dict(result):
    return {"token_count_a": result.token_count_a, "token_count_b": result.token_count_b,
            "token_lcs_similarity": result.lcs_similarity,
            "token_ngram_cosine_similarity": result.ngram_cosine_similarity,
            "ast_node_similarity": result.ast_node_cosine_similarity,
            "ast_edge_similarity": result.ast_edge_cosine_similarity,
            "local_clone_match_count": len(result.matches), "covered_tokens_a": result.covered_tokens_a,
            "covered_tokens_b": result.covered_tokens_b, "token_coverage_a": result.coverage_a,
            "token_coverage_b": result.coverage_b}


def method_inventory(prepared):
    if prepared is None:
        return None
    return {"status": prepared.status.value, "diagnostics": list(prepared.diagnostics),
            "methods": [{"method_id": safe(x.method.id), "name": method_name(x.method),
                         "kind": x.kind.value, "eligible_for_matching": x.eligible_for_matching,
                         "semantic_status": x.semantic.status.value if x.semantic else None,
                         "diagnostics": list(x.diagnostics)} for x in prepared.methods]}


def runtime_measure(src_a, src_b, cfg, warmups, reps):
    pa = prepare_java_source(src_a, cfg); pb = prepare_java_source(src_b, cfg)
    for _ in range(warmups):
        analyze_java_sources(src_a, src_b, cfg)
        compare_prepared_sources(pa, pb)
    complete, prepared = [], []
    for _ in range(reps):
        t = time.perf_counter_ns(); analyze_java_sources(src_a, src_b, cfg); complete.append(time.perf_counter_ns() - t)
        t = time.perf_counter_ns(); compare_prepared_sources(pa, pb); prepared.append(time.perf_counter_ns() - t)
    return {"complete_ns": complete, "prepared_comparison_ns": prepared}


def classify_failure(error):
    name = type(error).__name__.lower()
    if "resource" in name or "limit" in name: return "resource_limit"
    if "parse" in name or "syntax" in name: return "invalid_input"
    return "analysis_failure"


def intended_inserted_declaration(source):
    match=re.search(r"\b(?:int|boolean)\s+unused\s*=\s*[^;]+;",source)
    if not match: return None
    return {"start_byte":len(source[:match.start()].encode("utf-8")),
            "end_byte":len(source[:match.end()].encode("utf-8")),"source_text":match.group(0)}


def write_csv(path, rows, fields):
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({k: "" if row.get(k) is None else json.dumps(safe(row[k]), ensure_ascii=False) if isinstance(row.get(k), (dict, list, tuple)) else row.get(k, "") for k in fields})


def summarize(pair_rows, runtime_rows):
    cat = defaultdict(list)
    for row in pair_rows: cat[row["category"]].append(row)
    category_rows = []
    for key in sorted(cat):
        rows = cat[key]
        item = {"category": key, "pair_count": len(rows)}
        for metric in METRICS:
            vals = [metric_value(r, metric) for r in rows]
            item[metric + "_available"] = sum(v is not None for v in vals)
            item[metric + "_mean"] = describe(vals)["mean"]
        category_rows.append(item)
    ablation = []
    for category, feature_a, feature_b in (("C04", "def_use_similarity", "liveness_aware_def_use_similarity"),
                                           ("C09", "def_use_similarity", "liveness_aware_def_use_similarity"),
                                           ("C05", "raw_expression_similarity", "constant_aware_expression_similarity"),
                                           ("C08", "raw_expression_similarity", "constant_aware_expression_similarity")):
        rows = [r for r in pair_rows if r["category"] == category]
        flat = [{"pair_id": r["pair_id"], "x": r.get("level_a", {}).get("metrics", {}).get(feature_a),
                 "y": r.get("level_a", {}).get("metrics", {}).get(feature_b)} for r in rows]
        d = paired_deltas(flat, "x", "y")
        ablation.append({"category": category, "feature_a": feature_a, "feature_b": feature_b,
                         "pair_ids": d["pair_ids"], "paired_count": len(d["deltas"]),
            "mean_delta_b_minus_a": describe(d["deltas"])["mean"]})
    labels = []
    for metric in METRICS:
        values = []; ys = []; ids = []
        for r in pair_rows:
            rel = r["behavioral_relationship"]
            if rel not in ("equivalent_by_construction", "behaviorally_different"): continue
            value = metric_value(r, metric)
            values.append(value); ys.append(rel == "equivalent_by_construction"); ids.append(r["pair_id"])
        pos = [v for v,y in zip(values,ys) if y and v is not None]
        neg = [v for v,y in zip(values,ys) if not y and v is not None]
        labels.append({"metric":metric,"available_positive":len(pos),"available_negative":len(neg),
                       "unavailable_positive":sum(y and v is None for v,y in zip(values,ys)),
                       "unavailable_negative":sum((not y) and v is None for v,y in zip(values,ys)),
                       "positive":describe(pos),"negative":describe(neg),
                       "mean_separation_positive_minus_negative":describe(pos)["mean"]-describe(neg)["mean"] if pos and neg else None,
                       "roc_auc":roc_auc(ys,values),"classification_at_0_50":classification(ys,values,0.50)})
    runtime_summary = []
    for cfg_name in ("A","B","C"):
        allv = [x["complete_ns"] for x in runtime_rows if x["configuration"] == cfg_name]
        medians = [statistics.median(v) for v in allv if v]
        runtime_summary.append({"configuration":cfg_name,"pair_count":len(medians),**describe(medians)})
    by_pair = defaultdict(dict)
    for r in runtime_rows: by_pair[r["pair_id"]][r["configuration"]] = r.get("complete_median_ns")
    ratios = {name: describe([runtime_ratio(v.get(name),v.get("A")) for v in by_pair.values() if v.get(name) is not None and v.get("A")]) for name in ("B","C")}
    common_rows = []
    for i, feature_a in enumerate(METRICS):
        for feature_b in METRICS[i + 1:]:
            subset = [r for r in pair_rows if r["behavioral_relationship"] in ("equivalent_by_construction", "behaviorally_different")
                      and metric_value(r, feature_a) is not None and metric_value(r, feature_b) is not None]
            ys = [r["behavioral_relationship"] == "equivalent_by_construction" for r in subset]
            common_rows.append({"feature_a": feature_a, "feature_b": feature_b,
                                "common_pair_ids": [r["pair_id"] for r in subset], "common_count": len(subset),
                                "auc_a_on_common": roc_auc(ys, [metric_value(r, feature_a) for r in subset]),
                                "auc_b_on_common": roc_auc(ys, [metric_value(r, feature_b) for r in subset])})
    return category_rows, ablation, labels, runtime_summary, ratios, common_rows


def metric_value(row, metric):
    legacy = row.get("legacy", {})
    legacy_keys = {"lcs_similarity":"token_lcs_similarity", "ngram_cosine_similarity":"token_ngram_cosine_similarity",
                   "ast_node_cosine_similarity":"ast_node_similarity", "ast_edge_cosine_similarity":"ast_edge_similarity"}
    if metric in legacy_keys:
        return legacy.get(legacy_keys[metric])
    return row.get("level_a", {}).get("metrics", {}).get(metric)


def main():
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--smoke", action="store_true")
    group.add_argument("--formal", action="store_true", help="Run all 100 pairs; explicit opt-in, not run during framework construction")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    cfg_data = json.loads((BASE / "config.json").read_text())
    outdir = args.output or (BASE / "smoke_results" if args.smoke else BASE / "results" / datetime.now(timezone.utc).strftime("formal_%Y%m%dT%H%M%SZ"))
    outdir = outdir.resolve()
    try:
        outdir.relative_to(BASE.resolve())
    except ValueError:
        parser.error("output must remain under benchmarks/evaluation_v1/")
    if outdir.exists() and any(outdir.iterdir()):
        parser.error(f"output directory is not empty: {outdir}")
    outdir.mkdir(parents=True, exist_ok=True)
    manifest, all_pairs = load_pairs()
    if hashlib.sha256((DATA/"manifest.json").read_bytes()).hexdigest() != cfg_data["dataset_manifest_sha256"]:
        parser.error("controlled dataset manifest hash differs from the predeclared configuration")
    correspondence_doc = json.loads((BASE / "method_correspondence.json").read_text(encoding="utf-8"))
    correspondences = {x["pair_id"]: x for x in correspondence_doc["annotations"]}
    if len(correspondences) != len(all_pairs):
        parser.error("method correspondence annotations must uniquely cover the dataset pairs")
    ids = set(cfg_data["smoke_pair_ids"])
    pairs = [p for p in all_pairs if not args.smoke or p["pair_id"] in ids]
    warmups = cfg_data["runtime"]["smoke_warmups" if args.smoke else "formal_warmups"]
    reps = cfg_data["runtime"]["smoke_repetitions" if args.smoke else "formal_repetitions"]
    pair_rows, method_rows, match_rows, filtering_rows, folding_rows, runtime_rows, failures = [], [], [], [], [], [], []
    for ix, row in enumerate(pairs):
        corr = correspondences.get(row["pair_id"], {})
        design_row = {**row,"method_name_a":corr.get("method_name_a"),"method_name_b":corr.get("method_name_b")}
        base = {k:row.get(k) for k in ("pair_id","category","family_id","behavioral_relationship","expected_analysis_support","expected_analysis_support_a","expected_analysis_support_b","target_analysis_technique","source_a","source_b","transformation_description")}
        try:
            sa, sb = file_source(row["source_a"]), file_source(row["source_b"])
            cfgB = config("B")
            pa = prepare_java_source(sa, cfgB); pb = prepare_java_source(sb, cfgB)
            levela = one_level_a(design_row, pa.static_analysis, pb.static_analysis)
            mode_results = {}
            for name in ("A","B","C"):
                cfg = config(name)
                result = analyze_java_sources(sa,sb,cfg)
                mode_results[name] = {"legacy":legacy_dict(result),"level_b":level_b(result,design_row.get("method_name_a"),design_row.get("method_name_b")),
                                      "inventory_a":method_inventory(result.static_analysis.prepared_a) if result.static_analysis else None,
                                      "inventory_b":method_inventory(result.static_analysis.prepared_b) if result.static_analysis else None}
            # E1 uses its own exact public configurations; no score-directed selection.
            e1 = {}
            if row["category"] in ("C01","C02"):
                for nm in cfg_data["e1_normalization_modes"]:
                    result = analyze_java_sources(sa,sb,config("A",nm,static=False))
                    e1[nm] = legacy_dict(result)
            pair_result = {**base,"status":"available","legacy":mode_results["A"]["legacy"],"level_a":levela,"configurations":mode_results,"e1_normalization":e1,
                           "witness":row.get("witness"),"method_name_a":design_row.get("method_name_a"),"method_name_b":design_row.get("method_name_b"),
                           "correspondence_annotation":corr}
            pair_rows.append(pair_result)
            for metric, score in levela.get("metrics", {}).items():
                method_rows.append({"pair_id":row["pair_id"],"side":"design_correspondence",
                                    "method_id_a":levela.get("method_id_a"),"method_id_b":levela.get("method_id_b"),
                                    "metric":metric,"score":score,"status":levela.get("evidence",{}).get(metric,{}).get("status")})
            for name in ("B","C"):
                comp = mode_results[name]["level_b"]
                match_rows.append({"pair_id":row["pair_id"],"configuration":name,"matching_mode":comp["matching_mode"] if comp else None,
                                   "selected_pairs":comp["selected_pairs"] if comp else None,"candidate_scores":comp["candidate_scores"] if comp else None,
                                   "unmatched_a":comp["unmatched_a"] if comp else None,"unmatched_b":comp["unmatched_b"] if comp else None,
                                   "coverage":comp["symmetric_coverage"] if comp else None,"status":comp["status"] if comp else "unavailable",
                                   "known_correspondence_recovered":any(x["corresponds_to_design_pair"] for x in comp["selected_pairs"]) if comp else None,
                                   "correct_fallback_count":sum(x["corresponds_to_design_pair"] and x["admission_reason"] == "constant_aware_fallback" for x in comp["selected_pairs"]) if comp else None,
                                   "incorrect_fallback_count":sum((not x["corresponds_to_design_pair"]) and x["admission_reason"] == "constant_aware_fallback" for x in comp["selected_pairs"]) if comp else None})
            for side in ("a","b"):
                f=levela.get("filtering_"+side,[]); fl=levela.get("folding_"+side,[])
                src = sa if side == "a" else sb
                for decision in f:
                    span = decision.get("span") or {}
                    fragment = src.encode("utf-8")[span.get("start_byte",0):span.get("end_byte",0)].decode("utf-8",errors="replace")
                    intended = "unused" in fragment
                    classification_label = ("eligible_pure_dead_filtered" if row["category"] == "C04" and intended and decision.get("filtered")
                                            else "eligible_pure_dead_retained" if row["category"] == "C04" and intended
                                            else "potentially_throwing_retained" if row["category"] == "C09" and intended and not decision.get("filtered")
                                            else "potentially_throwing_incorrectly_filtered" if row["category"] == "C09" and intended and decision.get("filtered")
                                            else "unrelated_candidate")
                    filtering_rows.append({"pair_id":row["pair_id"],"side":side,**decision,"source_fragment":fragment,
                                           "intended_inserted_statement":intended,"classification":classification_label})
                folding_rows.extend({"pair_id":row["pair_id"],"side":side,**x} for x in fl)
                if row["category"] in ("C04","C09"):
                    target=intended_inserted_declaration(src)
                    if target:
                        related=[x for x in f if "unused" in src.encode("utf-8")[x.get("span",{}).get("start_byte",0):x.get("span",{}).get("end_byte",0)].decode("utf-8",errors="replace")]
                        filtered=any(x.get("filtered") for x in related)
                        if row["category"]=="C04":
                            label="eligible_pure_dead_filtered" if filtered else "eligible_pure_dead_retained" if related else "eligible_pure_dead_candidate_missing"
                        else:
                            label="potentially_throwing_incorrectly_filtered" if filtered else "potentially_throwing_retained" if related else "potentially_throwing_candidate_missing"
                        filtering_rows.append({"pair_id":row["pair_id"],"side":side,"record_type":"intended_inserted_statement",
                                               "intended_statement_span":{"start_byte":target["start_byte"],"end_byte":target["end_byte"]},
                                               "source_fragment":target["source_text"],"candidate_decision_count":len(related),
                                               "filtered":filtered if related else None,"intended_inserted_statement":True,
                                               "classification":label})
            order = ("A","B","C")
            shift = ix % len(order)
            order = order[shift:] + order[:shift]
            for cfgname in order:
                cfg=config(cfgname)
                timing=runtime_measure(sa,sb,cfg,warmups,reps)
                runtime_rows.append({"pair_id":row["pair_id"],"configuration":cfgname,"repetitions":reps,
                                     "complete_ns":timing["complete_ns"],"complete_median_ns":statistics.median(timing["complete_ns"]),
                                     "prepared_comparison_ns":timing["prepared_comparison_ns"],
                                     "prepared_median_ns":statistics.median(timing["prepared_comparison_ns"])})
        except Exception as error:
            failures.append({**base,"status":classify_failure(error),"exception":type(error).__name__,"message":str(error)})
            pair_rows.append({**base,"status":classify_failure(error),"failure":{"exception":type(error).__name__,"message":str(error)},
                              "level_a":{"status":"unavailable","reason":str(error),"metrics":{}},"configurations":{},"e1_normalization":{}})
    category_rows, ablation, discrimination, runtime_summary, ratios, common_rows = summarize(pair_rows,runtime_rows)
    e6 = []
    for cfgname in ("B","C"):
        selected = [m for m in match_rows if m["configuration"] == cfgname]
        known = [m for m in selected if m.get("known_correspondence_recovered") is not None]
        e6.append({"configuration":cfgname,"known_correspondence_recovered":sum(bool(m["known_correspondence_recovered"]) for m in known),
                   "known_correspondence_missed":sum(not m["known_correspondence_recovered"] for m in known),
                   "additional_correct_fallback_matches":sum(m.get("correct_fallback_count") or 0 for m in selected),
                   "additional_incorrect_fallback_matches":sum(m.get("incorrect_fallback_count") or 0 for m in selected),
                   "mean_matching_coverage":describe([m.get("coverage") for m in selected])["mean"],
                   "pair_count":len(selected)})
    constant_ablation=[]
    for r in pair_rows:
        if r["category"] not in ("C05","C08"): continue
        raw=r.get("level_a",{}).get("metrics",{}).get("raw_expression_similarity")
        folded=r.get("level_a",{}).get("metrics",{}).get("constant_aware_expression_similarity")
        delta=folded-raw if raw is not None and folded is not None else None
        evidence=r.get("level_a",{})
        folds_a=evidence.get("folding_a",[]) or []; folds_b=evidence.get("folding_b",[]) or []
        fold_count=len(folds_a)+len(folds_b)
        if r["category"]=="C05":
            interpretation="equivalent_constant_rewrite; fold evidence and score change are descriptive, not equivalence proof"
            if delta is not None and delta>0 and fold_count: interpretation="equivalent_constant_rewrite_with_fold_evidence_and_increased_similarity"
        else:
            interpretation="different_constant_control; score change is descriptive, not a clone label"
            if delta is not None and delta>0: interpretation="similarity_increase_on_behaviorally_different_constant_case_collision_risk"
        constant_ablation.append({"pair_id":r["pair_id"],"category":r["category"],"behavioral_relationship":r["behavioral_relationship"],
                                  "raw_expression_similarity":raw,"constant_aware_expression_similarity":folded,
                                  "paired_delta":delta,"fold_evidence_count_a":len(folds_a),"fold_evidence_count_b":len(folds_b),
                                  "interpretation":interpretation})
    metadata={"schema_version":1,"run_kind":"smoke" if args.smoke else "formal","formal_results":bool(args.formal),
              "dataset_manifest_sha256":hashlib.sha256((DATA/"manifest.json").read_bytes()).hexdigest(),
              "frozen_release_commit":cfg_data["frozen_release_commit"],"pair_ids":[p["pair_id"] for p in pairs],
              "configuration":cfg_data,"environment":{"python":sys.version,"platform":platform.platform(),"machine":platform.machine(),
              "processor":platform.processor(),"cpu_count":os.cpu_count()},"warmups":warmups,"timed_repetitions":reps,
              "effective_api_config":safe(config("B")),
              "runtime_summary":runtime_summary,"runtime_overhead_ratios_vs_A":ratios}
    (outdir/"run_metadata.json").write_text(json.dumps(safe(metadata),indent=2,ensure_ascii=False,allow_nan=False)+"\n")
    with (outdir/"pair_results.jsonl").open("w",encoding="utf-8") as f:
        for r in pair_rows: f.write(json.dumps(safe(r),ensure_ascii=False,allow_nan=False)+"\n")
    metric_csv_rows=[]
    for r in pair_rows:
        cells={"pair_id":r["pair_id"],"category":r["category"],"status":r["status"]}
        for m in METRICS:
            cells[m]=metric_value(r,m)
            ev=r.get("level_a",{}).get("evidence",{}).get(m)
            cells[m+"__status"]=(ev or {}).get("status", "available" if cells[m] is not None else "unavailable")
        metric_csv_rows.append(cells)
    write_csv(outdir/"pair_metrics.csv",metric_csv_rows,["pair_id","category","status",*[x for m in METRICS for x in (m,m+"__status")]])
    write_csv(outdir/"method_metrics.csv",method_rows,["pair_id","side","method_id_a","method_id_b","metric","score","status"])
    write_csv(outdir/"matching_results.csv",match_rows,["pair_id","configuration","matching_mode","selected_pairs","candidate_scores","unmatched_a","unmatched_b","coverage","status","known_correspondence_recovered","correct_fallback_count","incorrect_fallback_count"])
    write_csv(outdir/"filtering_results.csv",filtering_rows,["pair_id","side","record_type","node_id","span","intended_statement_span","filtered","reason","source_fragment","candidate_decision_count","intended_inserted_statement","classification"])
    write_csv(outdir/"folding_results.csv",folding_rows,["pair_id","side","node_id","span","context","constant","reason"])
    write_csv(outdir/"runtime_results.csv",runtime_rows,["pair_id","configuration","repetitions","complete_ns","complete_median_ns","prepared_comparison_ns","prepared_median_ns"])
    write_csv(outdir/"category_summary.csv",category_rows,sorted({k for r in category_rows for k in r}))
    write_csv(outdir/"ablation_summary.csv",ablation,["category","feature_a","feature_b","pair_ids","paired_count","mean_delta_b_minus_a"])
    write_csv(outdir/"discrimination_summary.csv",discrimination,["metric","available_positive","available_negative","unavailable_positive","unavailable_negative","positive","negative","mean_separation_positive_minus_negative","roc_auc","classification_at_0_50"])
    write_csv(outdir/"common_subset_summary.csv",common_rows,["feature_a","feature_b","common_pair_ids","common_count","auc_a_on_common","auc_b_on_common"])
    write_csv(outdir/"matching_summary.csv",e6,["configuration","known_correspondence_recovered","known_correspondence_missed","additional_correct_fallback_matches","additional_incorrect_fallback_matches","mean_matching_coverage","pair_count"])
    write_csv(outdir/"constant_ablation.csv",constant_ablation,["pair_id","category","behavioral_relationship","raw_expression_similarity","constant_aware_expression_similarity","paired_delta","fold_evidence_count_a","fold_evidence_count_b","interpretation"])
    (outdir/"failures.json").write_text(json.dumps(safe(failures),indent=2,ensure_ascii=False,allow_nan=False)+"\n")
    print(json.dumps({"run_kind":metadata["run_kind"],"pairs":len(pair_rows),"failures":len(failures),"output":str(outdir)}))

if __name__ == "__main__": main()
