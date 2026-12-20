#!/usr/bin/env python3
"""Reproducibly render report materials from the frozen formal result files."""
import csv, hashlib, html, json, statistics
from pathlib import Path

ROOT=Path(__file__).resolve().parents[2]
FORMAL=ROOT/"benchmarks/evaluation_v1/results/formal_20261214T081914Z"
DATA=ROOT/"benchmarks/controlled_v1"
OUT=Path(__file__).resolve().parent
FIG=OUT/"figures"; FD=OUT/"figure_data"; EX=OUT/"examples"; VAL=OUT/"validation"
for p in (FIG,FD,EX,VAL): p.mkdir(parents=True,exist_ok=True)

def csvread(name):
    with (FORMAL/name).open(encoding="utf-8",newline="") as f: return list(csv.DictReader(f))
def csvwrite(path,rows):
    with path.open("w",encoding="utf-8",newline="") as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)
def fmt(v,n=4): return "unavailable" if v is None else f"{float(v):.{n}f}"
def mdtable(h,rows):
    return "| "+" | ".join(h)+" |\n|"+"|".join("---" for _ in h)+"|\n"+"\n".join("| "+" | ".join(map(str,r))+" |" for r in rows)
def tex(s):
    return str(s).replace("\\",r"\textbackslash{}").replace("_",r"\_").replace("%",r"\%").replace("&",r"\&").replace("#",r"\#")
def text(x,y,s,size=12,anchor="middle",color="#263238",weight="normal",rotate=None):
    tr=f' transform="rotate({rotate} {x} {y})"' if rotate is not None else ""
    return f'<text x="{x}" y="{y}" text-anchor="{anchor}" font-family="Arial,Helvetica,sans-serif" font-size="{size}" font-weight="{weight}" fill="{color}"{tr}>{html.escape(str(s))}</text>'
COLORS=["#356A8A","#D08A36","#4D8A72","#A85C5C","#796B9B","#6398A2"]
def grouped_svg(path,title,groups,series,ymax=1,ylabel="Similarity",notes=(),rotate=0,height=570):
    W=1160; L=90; R=30; T=72; B=155 if rotate else 115; pw=W-L-R; ph=height-T-B
    z=[f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{height}" viewBox="0 0 {W} {height}">','<rect width="100%" height="100%" fill="white"/>',text(W/2,34,title,20,weight="bold")]
    for i in range(6):
        v=ymax*i/5; y=T+ph*(1-v/ymax)
        z += [f'<line x1="{L}" y1="{y}" x2="{W-R}" y2="{y}" stroke="#dce2e5"/>',text(L-12,y+4,f"{v:.1f}",11,"end")]
    z += [f'<line x1="{L}" y1="{T}" x2="{L}" y2="{T+ph}" stroke="#59666d"/>',f'<line x1="{L}" y1="{T+ph}" x2="{W-R}" y2="{T+ph}" stroke="#59666d"/>',text(22,T+ph/2,ylabel,12,rotate=-90)]
    gw=pw/max(1,len(groups)); bw=min(34,gw*.72/max(1,len(series)))
    for gi,(lab,vals) in enumerate(groups):
        cx=L+gw*(gi+.5)
        for si,s in enumerate(series):
            v=vals.get(s)
            if v is None: continue
            x=cx-len(series)*bw/2+si*bw; h=ph*max(0,min(ymax,v))/ymax; y=T+ph-h
            z += [f'<rect x="{x:.2f}" y="{y:.2f}" width="{bw-2:.2f}" height="{h:.2f}" fill="{COLORS[si%len(COLORS)]}"/>',text(x+(bw-2)/2,y-4,f"{v:.2f}",9)]
        z.append(text(cx,T+ph+(18 if rotate else 22),lab,10,rotate=rotate))
    for i,n in enumerate(notes): z.append(text(W/2,T+ph+43+i*15,n,10,color="#45545b"))
    total=sum(len(s)*7+34 for s in series); x0=(W-total)/2
    for i,s in enumerate(series):
        x=x0+sum(len(a)*7+34 for a in series[:i])
        z += [f'<rect x="{x}" y="{height-20}" width="11" height="11" fill="{COLORS[i%len(COLORS)]}"/>',text(x+16,height-10,s,10,"start")]
    z.append("</svg>"); path.write_text("\n".join(z),encoding="utf-8")
def hbar_svg(path,title,rows,ref=.5,xlabel="ROC-AUC"):
    W=1160; H=650; L=320; R=55; T=70; B=55; pw=W-L-R; ph=H-T-B
    z=[f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">','<rect width="100%" height="100%" fill="white"/>',text(W/2,34,title,19,weight="bold")]
    for i in range(6):
        v=i/5; x=L+pw*v
        z += [f'<line x1="{x}" y1="{T}" x2="{x}" y2="{T+ph}" stroke="#e0e5e8"/>',text(x,T+ph+19,f"{v:.1f}",11)]
    x=L+pw*ref; z.append(f'<line x1="{x}" y1="{T}" x2="{x}" y2="{T+ph}" stroke="#222" stroke-width="2" stroke-dasharray="7,5"/>')
    step=ph/len(rows); bh=min(27,step*.62)
    for i,(lab,v,c) in enumerate(rows):
        y=T+step*(i+.5); z.append(text(L-12,y+4,lab,11,"end"))
        z += [f'<rect x="{L}" y="{y-bh/2}" width="{pw*v:.2f}" height="{bh}" fill="{c}"/>',text(L+pw*v+28,y+4,f"{v:.3f}",10,"start")]
    z.append(text(L+pw/2,H-8,xlabel,12))
    z.append(text(W/2,H-28,"Blue/green: def-use ablation pair; orange/red: expression ablation pair; gray: other features.",10,color="#4a565c"))
    z.append(text(L+pw*ref+25,T+16,"0.50 reference",10,"start"))
    z.append("</svg>"); path.write_text("\n".join(z),encoding="utf-8")

pairs=[json.loads(s) for s in (FORMAL/"pair_results.jsonl").read_text(encoding="utf-8").splitlines()]
byid={x["pair_id"]:x for x in pairs}
cats={r["category"]:r for r in csvread("category_summary.csv")}
disc=csvread("discrimination_summary.csv"); matching=csvread("matching_summary.csv")
runtime=csvread("runtime_results.csv"); filtering=csvread("filtering_results.csv")
analysis=json.loads((FORMAL/"formal_analysis.json").read_text(encoding="utf-8"))

# Figure 1, direct means of the stored normalization-mode values.
norm=[]
for c in ("C01","C02"):
  for mode in ("RAW","GENERIC","CONSISTENT"):
    for metric in ("token_lcs_similarity","token_ngram_cosine_similarity"):
      vals=[x["e1_normalization"][mode][metric] for x in pairs if x["category"]==c]
      norm.append(dict(category=c,mode=mode,metric=metric,n=len(vals),mean=statistics.mean(vals),source="pair_results.jsonl:e1_normalization"))
csvwrite(FD/"figure1_identifier_normalization.csv",norm)
nm={(r["category"],r["mode"],r["metric"]):r["mean"] for r in norm}
group=[]
for c in ("C01","C02"):
  for met,label in (("token_lcs_similarity","LCS"),("token_ngram_cosine_similarity","N-gram")):
    group.append((f"{c} {label}",{m:nm[c,m,met] for m in ("RAW","GENERIC","CONSISTENT")}))
grouped_svg(FIG/"figure1_identifier_normalization.svg","Figure 1. Identifier normalization (n=10 per category)",group,["RAW","GENERIC","CONSISTENT"],notes=["Category means; similarity scale 0 to 1."])

# Figure 2 structural evidence, figure 3 dependence evidence.
features2=[("ast_node_cosine_similarity","AST node"),("ast_edge_cosine_similarity","AST edge"),("cfg_node_similarity","CFG node"),("cfg_edge_similarity","CFG edge"),("cfg_similarity","CFG combined")]
rows2=[]
for c,rel in (("C01","equivalent control"),("C07","equivalent CFG rewrites"),("C08","different constants")):
  for k,label in features2: rows2.append(dict(category=c,relationship=rel,feature=label,n=cats[c][k+"_available"],mean=cats[c][k+"_mean"],source="category_summary.csv"))
csvwrite(FD/"figure2_control_flow.csv",rows2)
grouped_svg(FIG/"figure2_control_flow.svg","Figure 2. Structural evidence across control cases",[(c+" n=10",{lab:float(cats[c][k+"_mean"]) for k,lab in features2}) for c in ("C01","C07","C08")],[lab for _,lab in features2],notes=["C07 rewrites are equivalent; C08 changes behaviorally meaningful constants.","Lower structural similarity is descriptive, not automatically better or worse."])
features3=[("lcs_similarity","Token LCS"),("ngram_cosine_similarity","Token n-gram"),("ast_node_cosine_similarity","AST node"),("ast_edge_cosine_similarity","AST edge"),("def_use_similarity","Def-use"),("liveness_aware_def_use_similarity","Live def-use")]
rows3=[dict(category=c,relationship="equivalent" if c=="C03" else "behaviorally different",feature=lab,n=cats[c][k+"_available"],mean=cats[c][k+"_mean"],source="category_summary.csv") for c in ("C03","C06") for k,lab in features3]
csvwrite(FD/"figure3_data_dependence.csv",rows3)
grouped_svg(FIG/"figure3_data_dependence.svg","Figure 3. Lexical, syntactic, and dependence evidence",[(c+" "+("equivalent" if c=="C03" else "different"),{lab:float(cats[c][k+"_mean"]) for k,lab in features3}) for c in ("C03","C06")],[lab for _,lab in features3],notes=["All series share the 0–1 similarity axis; n=10 in each category."])

# Figure 4 liveness: means and only intended inserted-statement decisions.
rows4=[]; decision_rows=[]; delta={r["category"]:float(r["mean_delta_b_minus_a"]) for r in csvread("ablation_summary.csv") if r["category"] in ("C04","C09")}
for c in ("C04","C09"):
  for key,label in (("def_use_similarity","Original def-use"),("liveness_aware_def_use_similarity","Liveness-aware def-use")):
    vals=[x["level_a"]["metrics"][key] for x in pairs if x["category"]==c and x["level_a"].get("status")=="available"]
    rows4.append(dict(category=c,feature=label,n=len(vals),mean=statistics.mean(vals),source="pair_results.jsonl:level_a.metrics"))
  decisions=[r for r in filtering if r["pair_id"].startswith(c+"-") and r.get("record_type")=="intended_inserted_statement"]
  filt=sum(r.get("filtered")=="True" for r in decisions); retained=sum(r.get("filtered")=="False" for r in decisions)
  decision_rows.append(dict(category=c,intended_n=len(decisions),filtered=filt,retained=retained,incorrectly_filtered_throwing=filt if c=="C09" else "not applicable",source="filtering_results.csv intended_inserted_statement=True"))
csvwrite(FD/"figure4_liveness_ablation.csv",rows4); csvwrite(FD/"figure4_intended_filter_decisions.csv",decision_rows)
grouped_svg(FIG/"figure4_liveness_ablation.svg","Figure 4. Liveness-aware def-use ablation",[(c+" n=10",{r["feature"]:r["mean"] for r in rows4 if r["category"]==c}) for c in ("C04","C09")],["Original def-use","Liveness-aware def-use"],notes=[f"Paired deltas: C04 +{delta['C04']:.4f}; C09 {delta['C09']:.4f}.","Intended: pure dead filtered 10/10; throwing retained 10/10; throwing incorrectly filtered 0/10."])

# Figure 5 constant feature ablation.
rows5=[]
for c in ("C05","C08"):
  for k,label in (("raw_expression_similarity","Raw"),("constant_aware_expression_similarity","Constant-aware")):
    vals=[x["level_a"]["metrics"][k] for x in pairs if x["category"]==c and x["level_a"].get("status")=="available"]
    rows5.append(dict(category=c,feature=label,n=len(vals),mean=statistics.mean(vals),source="pair_results.jsonl:level_a.metrics"))
csvwrite(FD/"figure5_constant_ablation.csv",rows5)
delta5={r["category"]:float(r["mean_delta_b_minus_a"]) for r in csvread("ablation_summary.csv") if r["category"] in ("C05","C08")}
csvwrite(FD/"figure5_paired_deltas.csv",[dict(category=c,n=10,mean_delta=delta5[c],source="ablation_summary.csv") for c in ("C05","C08")])
grouped_svg(FIG/"figure5_constant_ablation.svg","Figure 5. Raw and constant-aware expression evidence",[(c+" n=10",{r["feature"]:r["mean"] for r in rows5 if r["category"]==c}) for c in ("C05","C08")],["Raw","Constant-aware"],notes=[f"Paired deltas: C05 +{delta5['C05']:.2f}; C08 {delta5['C08']:.2f}.","C08 includes collisions on behaviorally different constants."])

# Figure 6 overall and category-level system matching.
mb={r["configuration"]:r for r in matching}; mr=[]
for cfg,label in (("B","TOKEN_ONLY"),("C","SEMANTIC_ASSISTED")):
  r=mb[cfg]; n=int(r["pair_count"])
  mr.append(dict(mode=label,n=n,recovered=int(r["known_correspondence_recovered"]),missed=int(r["known_correspondence_missed"]),recall=int(r["known_correspondence_recovered"])/n,mean_coverage=float(r["mean_matching_coverage"]),correct_fallback=int(r["additional_correct_fallback_matches"]),incorrect_fallback=int(r["additional_incorrect_fallback_matches"]),source="matching_summary.csv"))
csvwrite(FD/"figure6_matching_overall.csv",mr)
cr=[]
for mode in ("B","C"):
  for c,r in analysis["E6"][mode]["by_category"].items():
    cr.append(dict(mode="TOKEN_ONLY" if mode=="B" else "SEMANTIC_ASSISTED",category=c,n=r["n"],recovered=r["recovered"],missed=r["missed"],recall=r["recall"],mean_coverage=r["mean_matching_coverage"],source="formal_analysis.json:E6"))
csvwrite(FD/"figure6_matching_by_category.csv",cr)
grouped_svg(FIG/"figure6_matching_overall.svg","Figure 6. Automatic target correspondence recovery (n=99)",[(r["mode"],{"Recovered share":r["recovered"]/99,"Missed share":r["missed"]/99,"Mean coverage":r["mean_coverage"]}) for r in mr],["Recovered share","Missed share","Mean coverage"],ylabel="Proportion",notes=["99 valid source pairs; recovery uses design-supplied method correspondence.","Fallback: SEMANTIC_ASSISTED 10 correct and 0 incorrect; TOKEN_ONLY 0 and 0."])
grouped_svg(FIG/"figure6_matching_by_category.svg","Figure 6 supplementary. Correspondence recall by category",[(f'C{i:02d}',{m:next(r["recall"] for r in cr if r["category"]==f'C{i:02d}' and r["mode"]==m) for m in ("TOKEN_ONLY","SEMANTIC_ASSISTED")}) for i in range(1,11)],["TOKEN_ONLY","SEMANTIC_ASSISTED"],notes=["C10 denominator is 9 because C10-P09 is invalid; other categories n=10."],rotate=-25,height=620)

# Figure 7 AUCs, common n=90.
display={"lcs_similarity":"Token LCS","ngram_cosine_similarity":"Token n-gram cosine","ast_node_cosine_similarity":"AST node cosine","ast_edge_cosine_similarity":"AST edge cosine","cfg_node_similarity":"CFG node","cfg_edge_similarity":"CFG edge","cfg_similarity":"CFG combined","def_use_similarity":"Def-use","liveness_aware_def_use_similarity":"Liveness-aware def-use","raw_expression_similarity":"Raw expression","constant_aware_expression_similarity":"Constant-aware expression"}
auc=[]
for r in disc: auc.append(dict(feature=r["metric"],display_name=display[r["metric"]],positive_n=r["available_positive"],negative_n=r["available_negative"],common_n=90,auc=float(r["roc_auc"]),source="discrimination_summary.csv"))
csvwrite(FD/"figure7_auc.csv",auc)
hl={"def_use_similarity":"#356A8A","liveness_aware_def_use_similarity":"#4D8A72","raw_expression_similarity":"#D08A36","constant_aware_expression_similarity":"#A85C5C"}
hbar_svg(FIG/"figure7_controlled_discrimination_auc.svg","Figure 7. Controlled behavioral discrimination AUC (common n=90)",[(r["display_name"],r["auc"],hl.get(r["feature"],"#84939a")) for r in auc])

# Figure 8 runtime summaries and paired ratios from raw five-repetition rows.
rt=csvread("runtime_results.csv"); group={}
for r in rt: group.setdefault(r["configuration"],[]).append(r)
rs={}
for c,rr in group.items():
  f=[int(x["complete_median_ns"])/1e6 for x in rr]; p=[int(x["prepared_median_ns"])/1e6 for x in rr]
  rs[c]=dict(n=len(rr),full_mean=statistics.mean(f),full_median=statistics.median(f),full_sd=statistics.pstdev(f),prepared_mean=statistics.mean(p),prepared_median=statistics.median(p),prepared_sd=statistics.pstdev(p))
csvwrite(FD/"figure8_runtime.csv",[dict(configuration=c,pairs=rs[c]["n"],repetitions=5,full_mean_ms=rs[c]["full_mean"],full_median_ms=rs[c]["full_median"],full_sd_ms=rs[c]["full_sd"],prepared_mean_ms=rs[c]["prepared_mean"],prepared_median_ms=rs[c]["prepared_median"],prepared_sd_ms=rs[c]["prepared_sd"],source="runtime_results.csv") for c in ("A","B","C")])
by_pair={}
for r in rt: by_pair.setdefault(r["pair_id"],{})[r["configuration"]]=r
rat=[]
for c in ("B","C"):
  for kind,a,b in (("full","complete_median_ns","complete_median_ns"),("prepared","prepared_median_ns","prepared_median_ns")):
    vals=[float(by_pair[p][c][a])/float(by_pair[p]["A"][b]) for p in by_pair if c in by_pair[p] and "A" in by_pair[p]]
    rat.append(dict(comparison=c+"/A",measurement=kind,n=len(vals),mean_ratio=statistics.mean(vals),median_paired_ratio=statistics.median(vals),population_sd=statistics.pstdev(vals),source="runtime_results.csv paired by pair_id"))
csvwrite(FD/"figure8_paired_ratios.csv",rat)
grouped_svg(FIG/"figure8_runtime.svg","Figure 8. Full and prepared runtime",[(label,{ "Full analysis":rs[c]["full_median"],"Prepared comparison":rs[c]["prepared_median"]}) for c,label in (("A","A Legacy"),("B","B Static TOKEN_ONLY"),("C","C Static SEMANTIC_ASSISTED"))],["Full analysis","Prepared comparison"],max(rs[c]["full_median"] for c in rs)*1.25,"Median of per-pair medians (ms)",["99 valid pairs; each per-pair median is based on five measured repetitions.","Prepared comparison excludes preparation; medians are not full-analysis cost."],height=590)
grouped_svg(FIG/"figure8_paired_overhead.svg","Figure 8 supplementary. Paired overhead ratios versus A",[(r["comparison"]+" "+r["measurement"],{"Mean paired ratio":r["mean_ratio"],"Median paired ratio":r["median_paired_ratio"]}) for r in rat],["Mean paired ratio","Median paired ratio"],max(r["mean_ratio"] for r in rat)*1.25,"Runtime ratio",["Ratios are computed pairwise before aggregation; they are not ratios of aggregate medians."],rotate=-25,height=630)

# Extract the actual measured Java sources and evidence for selected representative pairs.
ids=["C02-P01","C03-P01","C06-P07","C04-P01","C09-P01","C05-P01","C07-P01","C10-P03","C10-P09","C08-P07"]
case_rows=[]; sections=[]
case_interpretation={
 "C02-P01":("Generic and consistent normalization align the renamed target under the design-supplied method correspondence; its recorded legacy token and AST scores are 1.0. This shows normalization on this pair, not semantic proof or general rename invariance.","Does not establish equivalence beyond its construction annotation or performance on arbitrary naming changes."),
 "C03-P01":("Declaration reordering reduces LCS to 0.8723 while AST and both def-use similarities remain 1.0. This is evidence that these features tolerate this independent reorder.","Does not show every statement reorder is independent or harmless."),
 "C06-P07":("The pair is labeled behaviorally different, but its Level A CFG, def-use, liveness-aware def-use, raw expression, and constant-aware expression scores are all 1.0. It is a concrete feature collision.","Does not establish equivalence; the witness and ground-truth justification govern this constructed case."),
 "C04-P01":("The inserted pure scalar value is unused and the intended-statement record says it was filtered; def-use rises from 0.8729 to 1.0 after liveness-aware projection.","Does not prove all dead statements are safe to remove or that source/analysis facts were altered."),
 "C09-P01":("The inserted 10/a evaluation is classified as potentially throwing and retained; the behavioral annotation records a divisor-zero witness causing an exception difference.","Does not establish complete exception handling for Java or that this inserted computation is harmless."),
 "C05-P01":("The equivalent constant rewrite has raw expression similarity 0 and constant-aware similarity 1, with fold evidence on the relevant side.","Does not make equal constant-aware scores a general semantic-equivalence test."),
 "C07-P01":("An equivalent supported control-flow rewrite has CFG combined similarity 0.5833 while AST node and edge similarities are 0.9891 and 0.9778.","Does not mean lower CFG similarity is a better match; the C07 category includes a range of CFG responses."),
 "C10-P03":("The file-level lexical similarities are high, but both automatic modes select helper(int)->int at token score 1.0 rather than the design-declared target method. This is a system-level non-target selection.","The source pair is unspecified behaviorally; it cannot establish whether the target methods are equivalent or different."),
 "C10-P09":("The intentionally invalid input is preserved with invalid_input status and no semantic feature score.","No semantic ground truth or method similarity conclusion follows from invalid syntax."),
 "C08-P07":("The pair is behaviorally different yet raw and constant-aware expression, CFG, and AST similarities are 1.0. It is an explicit expression-feature collision.","Does not imply equivalent behavior; changing meaningful constants can change outputs despite matching feature vectors.")
}
for pid in ids:
  x=byid[pid]; a=(DATA/x["source_a"]).read_text(encoding="utf-8"); b=(DATA/x["source_b"]).read_text(encoding="utf-8")
  (EX/f"{pid}_A.java").write_text(a,encoding="utf-8"); (EX/f"{pid}_B.java").write_text(b,encoding="utf-8")
  met=x.get("level_a",{}).get("metrics") or {}; leg=x.get("legacy") or {}
  ev={k:met.get(k) for k in ("cfg_similarity","def_use_similarity","liveness_aware_def_use_similarity","raw_expression_similarity","constant_aware_expression_similarity") if k in met}
  if pid=="C10-P03": ev["selected_non_target"]={m:[p for p in x["configurations"][m]["level_b"]["selected_pairs"] if not p["corresponds_to_design_pair"]] for m in ("B","C")}
  if pid=="C10-P09": ev["invalid_status"]=x["status"]
  if pid in ("C04-P01","C09-P01"): ev["intended_filtering"]=[{k:r.get(k) for k in ("filtered","reason","source_fragment","classification")} for r in filtering if r["pair_id"]==pid and r.get("record_type")=="intended_inserted_statement"]
  case_rows.append(dict(pair_id=pid,relationship=x["behavioral_relationship"],transformation=x["transformation_description"],source_a=f"examples/{pid}_A.java",source_b=f"examples/{pid}_B.java",legacy=leg,level_a_metrics=met,evidence=ev))
  demonstrates,does_not=case_interpretation[pid]
  sections.append(f"""## {pid}

Relationship: {x['behavioral_relationship']}. Transformation: {x['transformation_description']}

Legacy LCS {fmt(leg.get('token_lcs_similarity'))}; n-gram {fmt(leg.get('token_ngram_cosine_similarity'))}; AST node {fmt(leg.get('ast_node_similarity'))}; AST edge {fmt(leg.get('ast_edge_similarity'))}. Level A evidence: {json.dumps(ev,ensure_ascii=False)}.

Source A ({pid}_A.java):

    """+"\n".join(("    "+line.rstrip()) if line.strip() else "" for line in a.rstrip().splitlines())+f"""

Source B ({pid}_B.java):

    """+"\n".join(("    "+line.rstrip()) if line.strip() else "" for line in b.rstrip().splitlines())+f"""

**What this demonstrates:** {demonstrates}

**What it does not demonstrate:** {does_not}
""")
(EX/"cases.json").write_text(json.dumps(case_rows,indent=2,ensure_ascii=False,allow_nan=False)+"\n",encoding="utf-8")
(OUT/"representative_cases.md").write_text("# Representative measured dataset cases\n\nSource excerpts are copied from the dataset files; evidence comes from the saved formal records.\n\n"+"".join(sections),encoding="utf-8")

# Tables T1-T8 in both Markdown and LaTeX.
rel=analysis["dataset_behavioral_relationship_counts"]; sup=analysis["expected_support_sides"]
t1=[["Pairs","100"],["Source files","200"],["Template family IDs","100"],["Pairs per category","10 each"]]+[[f"Behavior: {k}",v] for k,v in rel.items()]+[[f"Source-side support: {k}",v] for k,v in sup.items()]
t2=[]
for c in ("C01","C02"):
  for mode in ("RAW","GENERIC","CONSISTENT"):
    e=analysis["E1"][c][mode]; t2.append([c,mode,e["token_lcs_similarity"]["count"],fmt(e["token_lcs_similarity"]["mean"]),fmt(e["token_lcs_similarity"]["median"]),fmt(e["token_ngram_cosine_similarity"]["mean"]),fmt(e["token_ngram_cosine_similarity"]["median"])])
t3=[]
for c in ("C01","C03","C06","C07","C08"):
  selected=features2 if c in ("C01","C07","C08") else features3
  relname="equivalent" if c in ("C01","C03","C07") else "behaviorally different"
  for key,label in selected:
    t3.append([c,relname,label,cats[c][key+"_available"],fmt(cats[c][key+"_mean"])])
t4=[]
for c in ("C04","C09"):
  e=analysis["E4"][c]; t4.append([c,e["paired_n"],fmt(e["original_def_use"]["mean"]),fmt(e["liveness_aware_def_use"]["mean"]),fmt(e["paired_delta_liveness_minus_original"]["mean"]),f'{e["delta_increased"]}/{e["delta_unchanged"]}/{e["delta_decreased"]}',f'filtered {decision_rows[0 if c=="C04" else 1]["filtered"]}/10; retained {decision_rows[0 if c=="C04" else 1]["retained"]}/10; throwing incorrectly filtered {decision_rows[1]["incorrectly_filtered_throwing"]}/10' if c=="C09" else f'filtered {decision_rows[0]["filtered"]}/10; retained {decision_rows[0]["retained"]}/10'])
for c in ("C05","C08"):
  e=analysis["E5"][c]; t4.append([c,e["paired_n"],fmt(e["raw"]["mean"]),fmt(e["constant_aware"]["mean"]),fmt(e["paired_delta_constant_aware_minus_raw"]["mean"]),f'{e["increased"]}/{e["unchanged"]}/{e["decreased"]}',f'{e["fold_events"]} fold events'])
t5=[[r["mode"],99,r["recovered"],r["missed"],fmt(r["recall"]),fmt(r["mean_coverage"]),r["correct_fallback"],r["incorrect_fallback"]] for r in mr]
t5c=[[r["category"],r["mode"],r["n"],r["recovered"],r["missed"],fmt(r["recall"])] for r in cr]
t6=[]
for r in disc:
  p=json.loads(r["positive"]); n=json.loads(r["negative"]); cm=json.loads(r["classification_at_0_50"])
  t6.append([r["metric"],f'{p["count"]}/{n["count"]}',fmt(r["roc_auc"]),f'{cm["tp"]}/{cm["fp"]}/{cm["tn"]}/{cm["fn"]}',f'{fmt(cm["precision"])}/{fmt(cm["recall"])}/{fmt(cm["f1"])}',f'{r["unavailable_positive"]}/{r["unavailable_negative"]}'])
t7=[[c,rs[c]["n"],f'{fmt(rs[c]["full_mean"],3)}/{fmt(rs[c]["full_median"],3)}/{fmt(rs[c]["full_sd"],3)}',f'{fmt(rs[c]["prepared_mean"],3)}/{fmt(rs[c]["prepared_median"],3)}/{fmt(rs[c]["prepared_sd"],3)}'] for c in ("A","B","C")]
t7b=[[r["comparison"],r["measurement"],r["n"],fmt(r["mean_ratio"]),fmt(r["median_paired_ratio"]),fmt(r["population_sd"])] for r in rat]
t8=[[x["pair_id"],x["relationship"],x["transformation"][:65],fmt(x["legacy"].get("token_lcs_similarity")),fmt(x["level_a_metrics"].get("def_use_similarity")),fmt(x["level_a_metrics"].get("liveness_aware_def_use_similarity")),fmt(x["level_a_metrics"].get("raw_expression_similarity")),fmt(x["level_a_metrics"].get("constant_aware_expression_similarity"))] for x in case_rows]
tables=[
("T1 Dataset composition and support",["Item","Count"],t1),
("T2 E1 normalization",["Category","Mode","n","LCS mean","LCS median","N-gram mean","N-gram median"],t2),
("T3 E2/E3 structural and dependence",["Category","Relationship","Feature","Available n","Mean"],t3),
("T4 E4/E5 ablations",["Category","n","A mean","B mean","Paired delta","Up/same/down","Decision/fold evidence"],t4),
("T5 E6 matching",["Mode","Valid n","Recovered","Missed","Recall","Mean coverage","Correct fallback","Incorrect fallback"],t5),
("T5 supplementary category recall",["Category","Mode","n","Recovered","Missed","Recall"],t5c),
("T6 E7 controlled discrimination",["Feature","Available +/−","AUC","TP/FP/TN/FN","P/R/F1","Unavailable +/−"],t6),
("T7 E8 runtime",["Mode","Pairs","Full mean/median/SD ms","Prepared mean/median/SD ms"],t7),
("T7 supplementary paired ratios",["Comparison","Kind","n","Mean ratio","Median paired ratio","Population SD"],t7b),
("T8 Representative limitations/cases",["Pair","Relationship","Transformation","LCS","DU","Live DU","Raw expr","Const expr"],t8)]
md=["# Result tables\n\nScores are similarities in [0,1]. Missing evidence is unavailable, not zero. E7 uses fixed threshold 0.50; standard deviations are population SD. Matching denominators exclude invalid C10-P09. E7 is controlled behavioral discrimination, not general clone classification."]
latex=["% Generated from frozen formal results. Requires booktabs."]
for i,(title,heads,rows) in enumerate(tables):
  md += ["\n## "+title+"\n",mdtable(heads,rows)]
  col="l"+"r"*(len(heads)-1)
  latex += [r"\begin{table}[ht]\centering\small",rf"\begin{{tabular}}{{{col}}}",r"\toprule"," & ".join(map(tex,heads))+r" \\",r"\midrule"]
  latex += [" & ".join(map(tex,row))+r" \\" for row in rows]
  latex += [r"\bottomrule",r"\end{tabular}",rf"\caption{{{tex(title)}}}",rf"\label{{tab:report{i+1}}}",r"\end{table}"]
(OUT/"result_tables.md").write_text("\n".join(md)+"\n",encoding="utf-8")
(OUT/"result_tables.tex").write_text("\n".join(latex)+"\n",encoding="utf-8")

# Evidence-focused findings and scope limits.
findings=f"""# Findings

## Identifier normalization

For C02 renaming (n=10), RAW LCS/n-gram means were {analysis['E1']['C02']['RAW']['token_lcs_similarity']['mean']:.3f}/{analysis['E1']['C02']['RAW']['token_ngram_cosine_similarity']['mean']:.3f}; GENERIC and CONSISTENT each averaged 1.0 on both. This is the measured lexical effect on these examples.

C01 formatting/comment pairs had RAW LCS/n-gram means {analysis['E1']['C01']['RAW']['token_lcs_similarity']['mean']:.3f}/{analysis['E1']['C01']['RAW']['token_ngram_cosine_similarity']['mean']:.3f}, while both normalized modes averaged 1.0.

## CFG structure and dependence

Level A C07 equivalent rewrites averaged {float(cats['C07']['cfg_similarity_mean']):.3f} combined CFG similarity, with AST node/edge means {float(cats['C07']['ast_node_cosine_similarity_mean']):.3f}/{float(cats['C07']['ast_edge_cosine_similarity_mean']):.3f}. Two C07 pairs had CFG similarity 1.0. C08 behaviorally different constants had CFG and AST node/edge means 1.0. C03 independent reordering retained def-use and live def-use mean 1.0; C06 changed dependencies had DU/live-DU means {float(cats['C06']['def_use_similarity_mean']):.3f}/{float(cats['C06']['liveness_aware_def_use_similarity_mean']):.3f} while LCS/AST-node means were {float(cats['C06']['lcs_similarity_mean']):.3f}/{float(cats['C06']['ast_node_cosine_similarity_mean']):.3f}. C06-P07 is a collision: all Level A features score 1.0 despite a different-behavior label.

## Liveness and throwing computations

On paired C04 cases, def-use mean moved from {analysis['E4']['C04']['original_def_use']['mean']:.4f} to {analysis['E4']['C04']['liveness_aware_def_use']['mean']:.4f}, delta +{analysis['E4']['C04']['paired_delta_liveness_minus_original']['mean']:.4f}; raw intended-statement decisions filtered pure dead computations in 10/10. For C09 the paired mean delta was 0; potentially throwing intended statements were retained 10/10 and incorrectly filtered 0/10. These observations cover these test inserts only.

## Constant-aware features

C05 raw expression mean was {analysis['E5']['C05']['raw']['mean']:.1f} and constant-aware mean 1.0, with 10/10 score increases and fold evidence. C08 had no mean change or fold events; C08-P07 nevertheless scored 1.0 on both expression metrics despite different constants and behavior.

## Automatic correspondence matching

Level B recovered {mb['B']['known_correspondence_recovered']}/99 targets in TOKEN_ONLY and {mb['C']['known_correspondence_recovered']}/99 in SEMANTIC_ASSISTED, recall {int(mb['B']['known_correspondence_recovered'])/99:.3f} and {int(mb['C']['known_correspondence_recovered'])/99:.3f}. Semantic-assisted added 10 correct, zero incorrect fallback pairs. Both modes selected a non-target helper in C10-P03. Correspondence is not behavioral equivalence.

## Controlled behavioral discrimination

All 11 feature metrics had 60 positive and 30 negative available values; AUC used the same 90 pairs. Live DU AUC was {next(float(r['roc_auc']) for r in disc if r['metric']=='liveness_aware_def_use_similarity'):.3f} vs {next(float(r['roc_auc']) for r in disc if r['metric']=='def_use_similarity'):.3f} DU; constant-aware expression AUC was {next(float(r['roc_auc']) for r in disc if r['metric']=='constant_aware_expression_similarity'):.3f} vs {next(float(r['roc_auc']) for r in disc if r['metric']=='raw_expression_similarity'):.3f} raw. CFG combined AUC was {next(float(r['roc_auc']) for r in disc if r['metric']=='cfg_similarity'):.3f}, below .5. These are descriptive synthetic-set results, without significance tests or threshold fitting.

## Runtime and prepared comparison

Across 99 valid pairs, median of per-pair full-runtime medians was {rs['A']['full_median']:.3f} ms (legacy), {rs['B']['full_median']:.3f} ms (static TOKEN_ONLY), and {rs['C']['full_median']:.3f} ms (static SEMANTIC_ASSISTED). Median paired full overhead ratios versus A were {next(r['median_paired_ratio'] for r in rat if r['comparison']=='B/A' and r['measurement']=='full'):.3f} for B/A and {next(r['median_paired_ratio'] for r in rat if r['comparison']=='C/A' and r['measurement']=='full'):.3f} for C/A. Prepared comparison medians were {rs['A']['prepared_median']:.3f}, {rs['B']['prepared_median']:.3f}, and {rs['C']['prepared_median']:.3f} ms; these omit preparation and are not full API costs. No performance conclusion is drawn from the small difference between B and C.

E1–E5 method feature comparisons use design-supplied Level A correspondences; E6 is Level B automatic selection; E8 reports public-API and prepared comparison timing.
"""
(OUT/"findings.md").write_text(findings,encoding="utf-8")
(OUT/"limitations.md").write_text("""# Limitations

- This is a synthetic controlled dataset, not representative of real Java systems. Behavioral relationships are not universal clone labels.
- The implementation supports a bounded scalar Java subset; nine source sides were unsupported, two valid sides had empty evidence, and one source was intentionally invalid.
- Analysis is intraprocedural. It does not establish whole-program or interprocedural behavior.
- CFG dataflow is flow-sensitive but abstract joins are path-insensitive and can lose correlations.
- General heap, pointer, and alias behavior are unsupported.
- Exception control flow is incomplete. C09 retention in 10/10 examples is not a proof of sound exception handling.
- Conservative initialization guards are not a complete Java definite-assignment or type checker.
- Frequency-vector and structural feature representations can collide. C06-P07 has all feature scores 1.0 despite different behavior; C08-P07 has expression scores 1.0 despite changed constants.
- The existing staged greedy matcher can select an unintended method pair; both modes selected the helper rather than the declared target in C10-P03.
- Matching threshold 0.50 was fixed and provisional, not tuned on these outcomes.
- The tool provides no general Java semantic-equivalence guarantee.
- No real-world clone detection accuracy was evaluated. Similarity does not establish plagiarism, authorship, or intent.
- Runtime measurements are from small synthetic programs on one WSL host, with five measured repetitions. Host scheduling and startup overhead limit generalization.
- Statistics are descriptive. No unrequested confidence intervals or significance claims are made.
""",encoding="utf-8")
(OUT/"README.md").write_text("""# Report materials v1

Materials are generated only from the frozen results in benchmarks/evaluation_v1/results/formal_20261214T081914Z. The generator does not run analysis or timing experiments.

Reproduce from repository root:

    .venv/bin/python benchmarks/report_materials_v1/generate_report_materials.py
    .venv/bin/python benchmarks/report_materials_v1/validate_report_materials.py

Only Python standard library facilities are used. Matplotlib, NumPy, pandas, and Pillow were unavailable, so figures are SVG only; PNG/PDF were not generated. Exact plotted data and source-result provenance are included as CSV in figure_data.

Contents: figures (eight core and supplementary panels), figure_data, Markdown/LaTeX tables, findings, limitations, actual representative source copies, and validation artifacts. Behavioral labels are controlled constructed relationships, not universal clone labels. Similarity does not establish equivalence, plagiarism, authorship, or intent.
""",encoding="utf-8")

# Verify key numerical comparisons independently from per-pair records.
checks=[]
def ck(label,a,e):
  ok=abs(a-e)<1e-12; checks.append(dict(check=label,actual=a,expected=e,passed=ok)); assert ok,label
for c,a,b,e in (("C04","def_use_similarity","liveness_aware_def_use_similarity",.12028297969182865),("C09","def_use_similarity","liveness_aware_def_use_similarity",0),("C05","raw_expression_similarity","constant_aware_expression_similarity",1),("C08","raw_expression_similarity","constant_aware_expression_similarity",0)):
  vals=[x["level_a"]["metrics"][b]-x["level_a"]["metrics"][a] for x in pairs if x["category"]==c and x["level_a"].get("status")=="available"]; ck(c+" paired mean delta",statistics.mean(vals),e)
ck("E6 recall improvement",int(mb["C"]["known_correspondence_recovered"])/99-int(mb["B"]["known_correspondence_recovered"])/99,10/99)
am={r["metric"]:float(r["roc_auc"]) for r in disc}
ck("E7 live-DU AUC gain",am["liveness_aware_def_use_similarity"]-am["def_use_similarity"],.0627777777777778)
ck("E7 constant-aware expression AUC gain",am["constant_aware_expression_similarity"]-am["raw_expression_similarity"],.0888888888888889)
for label,c,e in (("E8 B/A paired median full ratio","B/A",4.491040931857258),("E8 C/A paired median full ratio","C/A",4.319121528057763)):
  v=next(r["median_paired_ratio"] for r in rat if r["comparison"]==c and r["measurement"]=="full"); ck(label,v,e)
form_entries=(FORMAL/"SHA256SUMS.txt").read_text().splitlines()
assert len(form_entries)==33
for line in form_entries:
  h,rel=line.split("  ",1); assert hashlib.sha256((FORMAL/rel).read_bytes()).hexdigest()==h,rel
assert hashlib.sha256((FORMAL/"SHA256SUMS.txt").read_bytes()).hexdigest()=="646f5c51ab52601e4ac173d41bb8f589f6ca25ec08c2c3ab20732983ad36c407"
assert hashlib.sha256((DATA/"manifest.json").read_bytes()).hexdigest()=="ff42ea7ad4d7884327b8f491821a94e7262c82f02adac54eaddce6f285562884"
checks.insert(0,dict(check="formal result checksums",entries=33,passed=True))
checks.insert(1,dict(check="source manifest hash",passed=True))
(VAL/"numerical_verification.json").write_text(json.dumps(checks,indent=2,allow_nan=False)+"\n",encoding="utf-8")
(VAL/"preflight.json").write_text(json.dumps({"head":"b45d04cc842702e11c2ad0697d8ad05e09bef769","tag":"b45d04cc842702e11c2ad0697d8ad05e09bef769","dataset_manifest_sha256":hashlib.sha256((DATA/"manifest.json").read_bytes()).hexdigest(),"formal_entries":33,"formal_manifest_sha256":hashlib.sha256((FORMAL/"SHA256SUMS.txt").read_bytes()).hexdigest(),"plotting_libraries_available":{"matplotlib":False,"numpy":False,"pandas":False,"PIL":False},"format":"SVG"},indent=2)+"\n",encoding="utf-8")
print(json.dumps({"figures":len(list(FIG.glob("*.svg"))),"figure_data_csv":len(list(FD.glob("*.csv"))),"representative_pairs":len(ids),"numerical_checks":len(checks),"passed":all(x.get("passed") for x in checks)},indent=2))
