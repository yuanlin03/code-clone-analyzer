#!/usr/bin/env python3
"""Validate report outputs against the immutable formal records."""
import csv, hashlib, json, math, statistics, subprocess, sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]
OUT=Path(__file__).resolve().parent
FORMAL=ROOT/"benchmarks/evaluation_v1/results/formal_20261214T081914Z"
DATA=ROOT/"benchmarks/controlled_v1"
def loadcsv(p):
    with p.open(encoding="utf-8",newline="") as f: return list(csv.DictReader(f))
checks=[]
def ok(name,condition,detail=None):
    if not condition: raise AssertionError(name+(" "+str(detail) if detail else ""))
    checks.append({"check":name,"passed":True,"detail":detail})
# Immutable release and inputs.
head=subprocess.check_output(["git","rev-parse","HEAD"],cwd=ROOT,text=True).strip()
tag=subprocess.check_output(["git","rev-parse","v1.0.0^{}"],cwd=ROOT,text=True).strip()
ok("frozen HEAD and tag",head==tag=="b45d04cc842702e11c2ad0697d8ad05e09bef769")
ok("production tree unchanged",subprocess.run(["git","diff","--quiet",head,"--","src","app.py","tests"],cwd=ROOT).returncode==0)
ok("dataset manifest hash",hashlib.sha256((DATA/"manifest.json").read_bytes()).hexdigest()=="ff42ea7ad4d7884327b8f491821a94e7262c82f02adac54eaddce6f285562884")
lines=(FORMAL/"SHA256SUMS.txt").read_text().splitlines()
ok("formal result manifest has 33 entries",len(lines)==33)
for line in lines:
    h,rel=line.split("  ",1)
    ok("formal checksum "+rel,hashlib.sha256((FORMAL/rel).read_bytes()).hexdigest()==h)
ok("formal result checksum manifest hash",hashlib.sha256((FORMAL/"SHA256SUMS.txt").read_bytes()).hexdigest()=="646f5c51ab52601e4ac173d41bb8f589f6ca25ec08c2c3ab20732983ad36c407")
result=subprocess.run([sys.executable,str(ROOT/"benchmarks/evaluation_v1/validate_results.py"),str(FORMAL)],cwd=ROOT,text=True,capture_output=True,check=True)
(OUT/"validation"/"formal_result_validator.log").write_text(result.stdout+result.stderr,encoding="utf-8")
ok("existing formal result validator",json.loads(result.stdout)["valid"] is True)
# Required output set and exact copied examples.
svg=sorted((OUT/"figures").glob("*.svg"))
ok("eight core SVG figures plus supplementary panels",len(svg)==10,[p.name for p in svg])
for name in ("figure1_identifier_normalization.svg","figure2_control_flow.svg","figure3_data_dependence.svg","figure4_liveness_ablation.svg","figure5_constant_ablation.svg","figure6_matching_overall.svg","figure6_matching_by_category.svg","figure7_controlled_discrimination_auc.svg","figure8_runtime.svg","figure8_paired_overhead.svg"):
    p=OUT/"figures"/name
    ok("figure file "+name,p.is_file() and "<svg" in p.read_text(encoding="utf-8"))
fig7=(OUT/"figures/figure7_controlled_discrimination_auc.svg").read_text(encoding="utf-8")
ok("Figure 7 reference line and ablation highlighting","0.50 reference" in fig7 and "def-use ablation pair" in fig7)
fig8=(OUT/"figures/figure8_runtime.svg").read_text(encoding="utf-8")
ok("Figure 8 runtime unit labels","(ms)" in fig8 and "Prepared comparison" in fig8)
ok("PNG/PDF omission documented", "PNG/PDF were not generated" in (OUT/"README.md").read_text())
# Check copied Java sources are byte-identical to dataset source paths.
cases=json.loads((OUT/"examples/cases.json").read_text(encoding="utf-8"))
manifest=json.loads((DATA/"manifest.json").read_text(encoding="utf-8"))
mp={x["pair_id"]:x for x in manifest["pairs"]}
ok("10 representative pair records",len(cases)==10)
for c in cases:
  for side in ("source_a","source_b"):
    orig=DATA/mp[c["pair_id"]][side]
    copied=OUT/c[side]
    ok(f"{c['pair_id']} {side} exact copy",hashlib.sha256(orig.read_bytes()).digest()==hashlib.sha256(copied.read_bytes()).digest())
# Recompute category-level plotted means directly from pair_results, then compare all plotted points.
raw=[json.loads(s) for s in (FORMAL/"pair_results.jsonl").read_text(encoding="utf-8").splitlines()]
metric_map={"AST node":"ast_node_cosine_similarity","AST edge":"ast_edge_cosine_similarity","CFG node":"cfg_node_similarity","CFG edge":"cfg_edge_similarity","CFG combined":"cfg_similarity","Token LCS":"lcs_similarity","Token n-gram":"ngram_cosine_similarity","Def-use":"def_use_similarity","Live def-use":"liveness_aware_def_use_similarity"}
f2=loadcsv(OUT/"figure_data/figure2_control_flow.csv")
f3=loadcsv(OUT/"figure_data/figure3_data_dependence.csv")
for r in f2+f3:
  key=metric_map[r["feature"]]
  vals=[x["level_a"]["metrics"].get(key) if key in ("cfg_node_similarity","cfg_edge_similarity","cfg_similarity","def_use_similarity","liveness_aware_def_use_similarity") else x["legacy"].get("ast_node_similarity" if key=="ast_node_cosine_similarity" else "ast_edge_similarity" if key=="ast_edge_cosine_similarity" else "token_lcs_similarity" if key=="lcs_similarity" else "token_ngram_cosine_similarity") for x in raw if x["category"]==r["category"] and x.get("status")=="available"]
  vals=[v for v in vals if v is not None]
  ok("raw category mean "+r["category"]+" "+r["feature"],len(vals)==int(r["n"]) and abs(statistics.mean(vals)-float(r["mean"]))<1e-12)
# Ablation recomputations from same-pair raw Level A records.
for cat,a,b,expected in (("C04","def_use_similarity","liveness_aware_def_use_similarity",.12028297969182865),("C09","def_use_similarity","liveness_aware_def_use_similarity",0),("C05","raw_expression_similarity","constant_aware_expression_similarity",1),("C08","raw_expression_similarity","constant_aware_expression_similarity",0)):
  vals=[x["level_a"]["metrics"][b]-x["level_a"]["metrics"][a] for x in raw if x["category"]==cat and x["level_a"].get("status")=="available"]
  ok(cat+" paired mean delta",len(vals)==10 and abs(statistics.mean(vals)-expected)<1e-12)
# Intended statement counts only.
fr=loadcsv(FORMAL/"filtering_results.csv")
for cat,want_filtered,want_retained in (("C04",10,0),("C09",0,10)):
  items=[r for r in fr if r["pair_id"].startswith(cat+"-") and r.get("record_type")=="intended_inserted_statement"]
  ok(cat+" intended filtering denominator",len(items)==10)
  ok(cat+" intended filtering outcomes",sum(r["filtered"]=="True" for r in items)==want_filtered and sum(r["filtered"]=="False" for r in items)==want_retained)
# Matching recall and E7 AUC gain.
ms={r["configuration"]:r for r in loadcsv(FORMAL/"matching_summary.csv")}
ok("E6 recovery and recall",int(ms["C"]["known_correspondence_recovered"])==75 and int(ms["B"]["known_correspondence_recovered"])==65 and abs((75-65)/99-10/99)<1e-15)
ds={r["metric"]:r for r in loadcsv(FORMAL/"discrimination_summary.csv")}
f7=loadcsv(OUT/"figure_data/figure7_auc.csv")
ok("all 11 plotted AUCs sourced",len(f7)==11 and all(abs(float(r["auc"])-float(ds[r["feature"]]["roc_auc"]))<1e-12 for r in f7))
ok("E7 live-DU AUC gain",abs((float(ds["liveness_aware_def_use_similarity"]["roc_auc"])-float(ds["def_use_similarity"]["roc_auc"]))-.0627777777777778)<1e-12)
ok("E7 constant expression AUC gain",abs((float(ds["constant_aware_expression_similarity"]["roc_auc"])-float(ds["raw_expression_similarity"]["roc_auc"]))-.0888888888888889)<1e-12)
# Recompute paired runtime ratios from the raw five-repeat records.
rt=loadcsv(FORMAL/"runtime_results.csv"); idx={}
for r in rt: idx.setdefault(r["pair_id"],{})[r["configuration"]]=r
rr=loadcsv(OUT/"figure_data/figure8_paired_ratios.csv")
for r in rr:
  field="complete_median_ns" if r["measurement"]=="full" else "prepared_median_ns"
  values=[float(idx[p][r["comparison"][0]][field])/float(idx[p]["A"][field]) for p in idx if r["comparison"][0] in idx[p] and "A" in idx[p]]
  ok("paired runtime ratio "+r["comparison"]+" "+r["measurement"],len(values)==int(r["n"]) and abs(statistics.median(values)-float(r["median_paired_ratio"]))<1e-12)
# Tables, findings, case examples, finite numeric data.
for f in ("README.md","findings.md","limitations.md","representative_cases.md","result_tables.md","result_tables.tex"):
  ok("report document "+f,(OUT/f).is_file() and (OUT/f).stat().st_size>100)
case_doc=(OUT/"representative_cases.md").read_text(encoding="utf-8")
ok("representative case interpretations populated","{demonstrates}" not in case_doc and "{does_not}" not in case_doc and case_doc.count("What this demonstrates")==10 and case_doc.count("What it does not demonstrate")==10)
ok("T1-T8 coverage",all(f"T{i}" in (OUT/"result_tables.md").read_text() for i in range(1,9)))
for p in (OUT/"figure_data").glob("*.csv"):
  for row in loadcsv(p):
    for v in row.values():
      try: n=float(v)
      except (ValueError,TypeError): continue
      ok("finite plotted numeric "+p.name,math.isfinite(n))
checks_path=OUT/"validation"/"report_validation.json"
checks_path.write_text(json.dumps({"schema_version":1,"passed_checks":len(checks),"failed_checks":0,"checks":checks},indent=2,allow_nan=False)+"\n",encoding="utf-8")
print(json.dumps({"valid":True,"passed_checks":len(checks),"figures":len(svg),"representative_pairs":len(cases)}))
