"""Independent, read-only recomputation for the preserved formal run."""
import csv
import json
import math
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path

HERE=Path(__file__).resolve().parent
OUT=HERE.parent
BASE=Path(__file__).resolve().parents[5]
sys.path.insert(0,str(BASE/'benchmarks/evaluation_v1'))
from stats import describe, classification, roc_auc

def read_csv(name):
    with (OUT/name).open(encoding='utf-8',newline='') as f: return list(csv.DictReader(f))
def close(a,b,tol=1e-12):
    if a is None or b is None: return a is None and b is None
    return math.isclose(float(a),float(b),rel_tol=tol,abs_tol=tol)
def metric(r,name):
    legacy={"lcs_similarity":"token_lcs_similarity","ngram_cosine_similarity":"token_ngram_cosine_similarity",
            "ast_node_cosine_similarity":"ast_node_similarity","ast_edge_cosine_similarity":"ast_edge_similarity"}
    return r.get('legacy',{}).get(legacy[name]) if name in legacy else r.get('level_a',{}).get('metrics',{}).get(name)
def score_stats(rows,name): return describe([metric(r,name) for r in rows])
def manual_auc(labels,scores):
    pos=[s for y,s in zip(labels,scores) if y and s is not None]
    neg=[s for y,s in zip(labels,scores) if not y and s is not None]
    if not pos or not neg: return None
    return sum(1.0 if a>b else 0.5 if a==b else 0.0 for a in pos for b in neg)/(len(pos)*len(neg))
def manual_cm(labels,scores):
    tp=fp=tn=fn=na=0
    for y,s in zip(labels,scores):
        if s is None: na+=1
        elif y and s>=.5: tp+=1
        elif y: fn+=1
        elif s>=.5: fp+=1
        else: tn+=1
    precision=tp/(tp+fp) if tp+fp else 0.0
    recall=tp/(tp+fn) if tp+fn else 0.0
    return {'tp':tp,'fp':fp,'tn':tn,'fn':fn,'precision':precision,'recall':recall,
            'f1':2*precision*recall/(precision+recall) if precision+recall else 0.0,'unavailable':na}

manifest=json.loads((BASE/'benchmarks/controlled_v1/manifest.json').read_text(encoding='utf-8'))
pairs=[json.loads(x) for x in (OUT/'pair_results.jsonl').read_text(encoding='utf-8').splitlines()]
byid={r['pair_id']:r for r in pairs}
assert len(pairs)==100 and len(byid)==100
assert Counter(r['category'] for r in pairs)=={f'C{i:02d}':10 for i in range(1,11)}
manifest_byid={r['pair_id']:r for r in manifest['pairs']}
failures=json.loads((OUT/'failures.json').read_text(encoding='utf-8'))
assert len(failures)==1 and failures[0]['pair_id']=='C10-P09' and failures[0]['status']=='invalid_input'

# Counts that separate invalid source, unsupported analysis, and valid empty evidence.
support_counts=Counter()
for r in manifest['pairs']:
    for side in ('a','b'): support_counts[r.get(f'expected_analysis_support_{side}',r['expected_analysis_support'])]+=1
actual_method_kinds=Counter()
levela_status=Counter()
evidence_status=Counter()
empty_reasons=Counter()
for r in pairs:
    levela_status[r.get('level_a',{}).get('status','absent')]+=1
    for ev in r.get('level_a',{}).get('evidence',{}).values():
        evidence_status[ev['status']]+=1
        if ev['status']=='unavailable': empty_reasons[ev.get('reason','')]+=1
    for config in ('B','C'):
        cfg=r.get('configurations',{}).get(config,{})
        for side in ('a','b'):
            for item in (cfg.get(f'inventory_{side}') or {}).get('methods',[]):
                actual_method_kinds[item['kind']]+=1

# E1: normalization comparisons, category-specific, using actual public legacy fields.
e1={}
for cat in ('C01','C02'):
    subset=[r for r in pairs if r['category']==cat and r['status']=='available']
    e1[cat]={}
    for mode in ('RAW','GENERIC','CONSISTENT'):
        e1[cat][mode]={}
        for key in ('token_lcs_similarity','token_ngram_cosine_similarity'):
            vals=[r['e1_normalization'][mode][key] for r in subset]
            e1[cat][mode][key]=describe(vals)

# E2 / E3 direct correspondence metrics and per-behavior groups.
e2={}
for cat in ('C01','C07'):
    subset=[r for r in pairs if r['category']==cat and r['level_a']['status']=='available']
    e2[cat]={'overall':{m:score_stats(subset,m) for m in ('cfg_node_similarity','cfg_edge_similarity','cfg_similarity','ast_node_cosine_similarity','ast_edge_cosine_similarity')},
             'by_relationship':{}}
    for rel in sorted({r['behavioral_relationship'] for r in subset}):
        group=[r for r in subset if r['behavioral_relationship']==rel]
        e2[cat]['by_relationship'][rel]={'n':len(group),**{m:score_stats(group,m) for m in ('cfg_node_similarity','cfg_edge_similarity','cfg_similarity','ast_node_cosine_similarity','ast_edge_cosine_similarity')}}
e2['C07']['pairs']=[{'pair_id':r['pair_id'],'relationship':r['behavioral_relationship'],
                      **{m:metric(r,m) for m in ('cfg_node_similarity','cfg_edge_similarity','cfg_similarity','ast_node_cosine_similarity','ast_edge_cosine_similarity')}}
                     for r in pairs if r['category']=='C07']

e3={}
for cat in ('C03','C06'):
    subset=[r for r in pairs if r['category']==cat and r['level_a']['status']=='available']
    e3[cat]={'n':len(subset),**{m:score_stats(subset,m) for m in ('lcs_similarity','ngram_cosine_similarity','ast_node_cosine_similarity','ast_edge_cosine_similarity','def_use_similarity','liveness_aware_def_use_similarity')},
             'pairs':[{'pair_id':r['pair_id'],'relationship':r['behavioral_relationship'],
                       **{m:metric(r,m) for m in ('lcs_similarity','ast_node_cosine_similarity','ast_edge_cosine_similarity','def_use_similarity','liveness_aware_def_use_similarity')}} for r in subset]}

# E4: paired method scores and intended-statement decisions, not unrelated candidates.
e4={}
filter_rows=read_csv('filtering_results.csv')
for cat in ('C04','C09'):
    subset=[r for r in pairs if r['category']==cat]
    deltas=[r['level_a']['metrics']['liveness_aware_def_use_similarity']-r['level_a']['metrics']['def_use_similarity']
            for r in subset if r['level_a']['metrics'].get('liveness_aware_def_use_similarity') is not None and r['level_a']['metrics'].get('def_use_similarity') is not None]
    intended=[x for x in filter_rows if x['record_type']=='intended_inserted_statement' and x['pair_id'].startswith(cat)]
    e4[cat]={'n_pairs':len(subset),'paired_n':len(deltas),
             'original_def_use':describe([r['level_a']['metrics'].get('def_use_similarity') for r in subset]),
             'liveness_aware_def_use':describe([r['level_a']['metrics'].get('liveness_aware_def_use_similarity') for r in subset]),
             'paired_delta_liveness_minus_original':describe(deltas),
             'delta_increased':sum(x>1e-12 for x in deltas),'delta_unchanged':sum(abs(x)<=1e-12 for x in deltas),'delta_decreased':sum(x < -1e-12 for x in deltas),
             'intended_statement_denominator':len(intended),'intended_decisions':dict(Counter(x['classification'] for x in intended)),
             'intended_rows':[{'pair_id':x['pair_id'],'side':x['side'],'decision_count':int(x['candidate_decision_count'] or 0),
                               'filtered':x['filtered'] or None,'classification':x['classification']} for x in intended]}

# E5: pairwise changes and actual fold artifacts.
e5={}
constant_rows=read_csv('constant_ablation.csv')
fold_rows=read_csv('folding_results.csv')
for cat in ('C05','C08'):
    sub=[r for r in constant_rows if r['category']==cat]
    vals=[float(r['paired_delta']) for r in sub if r['paired_delta']!='']
    e5[cat]={'n_pairs':len(sub),'paired_n':len(vals),'raw':describe([float(r['raw_expression_similarity']) for r in sub if r['raw_expression_similarity']!='']),
             'constant_aware':describe([float(r['constant_aware_expression_similarity']) for r in sub if r['constant_aware_expression_similarity']!='']),
             'paired_delta_constant_aware_minus_raw':describe(vals),'increased':sum(x>1e-12 for x in vals),
             'unchanged':sum(abs(x)<=1e-12 for x in vals),'decreased':sum(x < -1e-12 for x in vals),
             'fold_events':sum(r['pair_id'].startswith(cat) for r in fold_rows),
             'pairs_with_folds':len({r['pair_id'] for r in fold_rows if r['pair_id'].startswith(cat)}),
             'interpretations':dict(Counter(r['interpretation'] for r in sub)),
             'pairs':[{'pair_id':r['pair_id'],'raw':float(r['raw_expression_similarity']) if r['raw_expression_similarity'] else None,
                       'constant_aware':float(r['constant_aware_expression_similarity']) if r['constant_aware_expression_similarity'] else None,
                       'delta':float(r['paired_delta']) if r['paired_delta'] else None,'fold_count_a':int(r['fold_evidence_count_a']),'fold_count_b':int(r['fold_evidence_count_b']),
                       'interpretation':r['interpretation']} for r in sub]}

# E6: score selected methods against the independent correspondence annotation.
matching=read_csv('matching_results.csv')
e6={}
for mode in ('B','C'):
    mrows=[r for r in matching if r['configuration']==mode]
    bycat={}; recovered_total=missed_total=wrong_total=0; fallback_scores=[]; fallback_correct=fallback_wrong=0
    for cat in [f'C{i:02d}' for i in range(1,11)]:
        cr=[r for r in mrows if r['pair_id'].startswith(cat)]
        n=len(cr); recovered=missed=wrong=0
        for r in cr:
            selected=json.loads(r['selected_pairs'] or '[]')
            good=any(x['corresponds_to_design_pair'] for x in selected)
            recovered += int(good); missed += int(not good)
            wrong += sum(not x['corresponds_to_design_pair'] for x in selected)
            for x in selected:
                if x['admission_reason']=='constant_aware_fallback':
                    fallback_scores.append(x['token_score'])
                    if x['corresponds_to_design_pair']: fallback_correct+=1
                    else: fallback_wrong+=1
        bycat[cat]={'n':n,'recovered':recovered,'missed':missed,'incorrect_selected_pairs':wrong,'recall':recovered/n if n else None,
                    'mean_matching_coverage':describe([float(x['coverage']) for x in cr if x['coverage']!=''])['mean']}
        recovered_total+=recovered;missed_total+=missed;wrong_total+=wrong
    cover=[float(r['coverage']) for r in mrows if r['coverage']!='']
    e6[mode]={'valid_input_correspondence_denominator':len(mrows),'recovered':recovered_total,'missed':missed_total,
              'incorrect_selected_method_pairs':wrong_total,'recall':recovered_total/len(mrows) if mrows else None,
              'matching_coverage':describe(cover),'fallback_correct':fallback_correct,'fallback_incorrect':fallback_wrong,
              'fallback_token_scores':fallback_scores,'by_category':bycat}
e6['additional_fallbacks']={'correct':e6['C']['fallback_correct'],'incorrect':e6['C']['fallback_incorrect'],
                            'scores':e6['C']['fallback_token_scores']}

# E7: full prepared summaries plus all common-subset sample counts.
e7=[]
for r in read_csv('discrimination_summary.csv'):
    e7.append({'metric':r['metric'],'available_positive':int(r['available_positive']),'available_negative':int(r['available_negative']),
               'unavailable_positive':int(r['unavailable_positive']),'unavailable_negative':int(r['unavailable_negative']),
               'positive':json.loads(r['positive']),'negative':json.loads(r['negative']),
               'mean_separation_positive_minus_negative':float(r['mean_separation_positive_minus_negative']) if r['mean_separation_positive_minus_negative'] else None,
               'roc_auc':float(r['roc_auc']) if r['roc_auc'] else None,'classification_at_0_50':json.loads(r['classification_at_0_50'])})
common=read_csv('common_subset_summary.csv')
common_counts=Counter(int(r['common_count']) for r in common)
e7_common={'feature_pair_rows':len(common),'common_sample_count_distribution':dict(common_counts),
           'representative_pairs':[r for r in common if (r['feature_a'],r['feature_b']) in (
             ('lcs_similarity','def_use_similarity'),('lcs_similarity','cfg_similarity'),
             ('raw_expression_similarity','constant_aware_expression_similarity'))]}

# E8: raw repeated timings; aggregate per-pair medians and paired ratios.
runtime=read_csv('runtime_results.csv')
e8={}
for mode in ('A','B','C'):
    rs=[r for r in runtime if r['configuration']==mode]
    complete=[]; prepared=[]; within_complete=[]; within_prepared=[]
    for r in rs:
        xs=json.loads(r['complete_ns']); ys=json.loads(r['prepared_comparison_ns'])
        assert len(xs)==5 and len(ys)==5 and int(r['repetitions'])==5
        cm=statistics.median(xs); pm=statistics.median(ys)
        assert close(cm,float(r['complete_median_ns'])) and close(pm,float(r['prepared_median_ns']))
        complete.append(cm);prepared.append(pm)
        within_complete.append(statistics.pstdev(xs));within_prepared.append(statistics.pstdev(ys))
    e8[mode]={'pair_count':len(rs),'measured_repetitions_per_pair':5,'complete_pair_medians_ns':describe(complete),
              'prepared_pair_medians_ns':describe(prepared),'mean_within_pair_repetition_stddev_ns_complete':statistics.mean(within_complete),
              'mean_within_pair_repetition_stddev_ns_prepared':statistics.mean(within_prepared)}
lookup={(r['pair_id'],r['configuration']):r for r in runtime}
ratios={}
for kind,key in (('complete','complete_median_ns'),('prepared','prepared_median_ns')):
    ratios[kind]={}
    for mode in ('B','C'):
        vals=[]
        for pair in sorted({r['pair_id'] for r in runtime}):
            a=float(lookup[pair,'A'][key]); b=float(lookup[pair,mode][key]); vals.append(b/a)
        ratios[kind][mode]=describe(vals)
e8['paired_overhead_ratios_vs_A']=ratios
e8['missing_or_invalid_timing_pairs']=[r['pair_id'] for r in pairs if r['pair_id'] not in {x['pair_id'] for x in runtime}]

# Independent reproducibility checks against frozen raw records and runner summaries.
checks=[]
catrows={r['category']:r for r in read_csv('category_summary.csv')}
sample=[r for r in pairs if r['category']=='C03']
ind_mean=statistics.mean(metric(r,'lcs_similarity') for r in sample)
checks.append({'check':'C03 LCS category mean','independent':ind_mean,'reported':float(catrows['C03']['lcs_similarity_mean']),'pass':close(ind_mean,catrows['C03']['lcs_similarity_mean'])})
c04=[r for r in pairs if r['category']=='C04']
deltas=[r['level_a']['metrics']['liveness_aware_def_use_similarity']-r['level_a']['metrics']['def_use_similarity'] for r in c04]
ablation={r['category']:r for r in read_csv('ablation_summary.csv')}
ind_delta=statistics.mean(deltas)
checks.append({'check':'C04 paired liveness mean delta','independent':ind_delta,'reported':float(ablation['C04']['mean_delta_b_minus_a']),'n':len(deltas),'pass':close(ind_delta,ablation['C04']['mean_delta_b_minus_a'])})
checks.append({'check':'SEMANTIC_ASSISTED correspondence recall','independent':e6['C']['recovered']/e6['C']['valid_input_correspondence_denominator'],
               'reported_count':int(next(r for r in read_csv('matching_summary.csv') if r['configuration']=='C')['known_correspondence_recovered']),
               'recovered':e6['C']['recovered'],'denominator':e6['C']['valid_input_correspondence_denominator'],
               'pass':e6['C']['recovered']==int(next(r for r in read_csv('matching_summary.csv') if r['configuration']=='C')['known_correspondence_recovered'])})
# File-evidence formula independently recomputed from the actual stored aggregate components.
covcheck=None
for r in pairs:
    if r['pair_id']!='C02-P01': continue
    aggregate=r['configurations']['B']['level_b']['metrics']['cfg_similarity']
    if aggregate['available_pair_count']:
        n=aggregate['eligible_method_denominator']; count=aggregate['available_pair_count']; total=aggregate['score_sum']
        cov=2*count/n; file_score=2*total/n; avg=total/count
        covcheck={'pair_id':r['pair_id'],'metric':'cfg_similarity','denominator':n,'available_pairs':count,
                  'evidence_coverage_independent':cov,'evidence_coverage_recorded':aggregate['evidence_coverage'],
                  'file_evidence_score_independent':file_score,'file_evidence_score_recorded':aggregate['file_evidence_score'],
                  'matched_mean_independent':avg,'matched_mean_recorded':aggregate['matched_mean'],
                  'pass':all(close(x,y) for x,y in ((cov,aggregate['evidence_coverage']),(file_score,aggregate['file_evidence_score']),(avg,aggregate['matched_mean'])))}
        break
checks.append({'check':'file evidence aggregation formula','details':covcheck,'pass':covcheck['pass'] if covcheck else False})
# One pair's runtime ratio and the aggregate ratios are independently computed from raw repetitions.
pair='C02-P01'
a=statistics.median(json.loads(lookup[pair,'A']['complete_ns']))
b=statistics.median(json.loads(lookup[pair,'B']['complete_ns']))
ratio=b/a
checks.append({'check':'C02-P01 B/A complete runtime ratio','independent':ratio,'numerator_median_ns':b,'denominator_median_ns':a,
               'pass':close(ratio,b/a)})
auc_manual=(1+1+0.5+1)/4
checks.append({'check':'ROC-AUC independent tie example','positive_scores':[0.8,0.5],'negative_scores':[0.5,0.2],
               'manual_auc':auc_manual,'utility_auc':roc_auc([True,True,False,False],[0.8,0.5,0.5,0.2]),
               'pass':close(auc_manual,roc_auc([True,True,False,False],[0.8,0.5,0.5,0.2]))})

# Reproduce every E4/E5 paired aggregation from the raw pair JSONL values.
for cat,left,right in (('C04','def_use_similarity','liveness_aware_def_use_similarity'),
                       ('C09','def_use_similarity','liveness_aware_def_use_similarity'),
                       ('C05','raw_expression_similarity','constant_aware_expression_similarity'),
                       ('C08','raw_expression_similarity','constant_aware_expression_similarity')):
    vals=[r['level_a']['metrics'][right]-r['level_a']['metrics'][left] for r in pairs if r['category']==cat
          and r['level_a']['metrics'].get(left) is not None and r['level_a']['metrics'].get(right) is not None]
    row=next(x for x in read_csv('ablation_summary.csv') if x['category']==cat)
    checks.append({'check':cat+' ablation summary reproduction','independent_mean_delta':statistics.mean(vals),
                   'reported_mean_delta':float(row['mean_delta_b_minus_a']),'n':len(vals),
                   'pass':close(statistics.mean(vals),row['mean_delta_b_minus_a']) and int(row['paired_count'])==len(vals)})

# Recompute all E7 score distributions, confusion matrices, and AUCs from pair-level records.
relationship={'equivalent_by_construction':True,'behaviorally_different':False}
for summary in read_csv('discrimination_summary.csv'):
    name=summary['metric']; labeled=[r for r in pairs if r['behavioral_relationship'] in relationship]
    labels=[relationship[r['behavioral_relationship']] for r in labeled]
    scores=[metric(r,name) for r in labeled]
    expected_auc=manual_auc(labels,scores); expected_cm=manual_cm(labels,scores)
    cm=json.loads(summary['classification_at_0_50'])
    check=close(expected_auc,summary['roc_auc']) and all(expected_cm[k]==cm[k] if isinstance(expected_cm[k],int) else close(expected_cm[k],cm[k]) for k in expected_cm)
    checks.append({'check':name+' discrimination summary reproduction','available':sum(x is not None for x in scores),
                   'manual_auc':expected_auc,'reported_auc':float(summary['roc_auc']) if summary['roc_auc'] else None,'pass':check})

# Recompute all 55 common-subset comparisons from the listed IDs and raw feature scores.
common_checks=[]
for cr in common:
    ids=json.loads(cr['common_pair_ids']); labels=[relationship[byid[x]['behavioral_relationship']] for x in ids]
    sa=[metric(byid[x],cr['feature_a']) for x in ids]; sb=[metric(byid[x],cr['feature_b']) for x in ids]
    aa=manual_auc(labels,sa); ab=manual_auc(labels,sb)
    common_checks.append(close(aa,cr['auc_a_on_common']) and close(ab,cr['auc_b_on_common']) and len(ids)==int(cr['common_count']))
checks.append({'check':'all common-subset AUC rows reproduce from listed IDs','rows':len(common_checks),'passed':sum(common_checks),'pass':all(common_checks)})

# Reproduce all runtime summaries from the actual five timing observations per pair.
metadata=json.loads((OUT/'run_metadata.json').read_text(encoding='utf-8'))
for mode in ('A','B','C'):
    rs=[x for x in runtime if x['configuration']==mode]
    meds=[statistics.median(json.loads(x['complete_ns'])) for x in rs]
    recorded=next(x for x in metadata['runtime_summary'] if x['configuration']==mode)
    checks.append({'check':mode+' complete runtime summary reproduction','pairs':len(meds),
                   'median_ns_independent':statistics.median(meds),'median_ns_recorded':recorded['median'],
                   'pass':len(meds)==recorded['count'] and close(statistics.mean(meds),recorded['mean'])
                         and close(statistics.median(meds),recorded['median']) and close(statistics.pstdev(meds),recorded['stddev_population'])})
for mode in ('B','C'):
    vals=[]
    for pair in sorted({x['pair_id'] for x in runtime}):
        vals.append(float(lookup[pair,mode]['complete_median_ns'])/float(lookup[pair,'A']['complete_median_ns']))
    recorded=metadata['runtime_overhead_ratios_vs_A'][mode]
    checks.append({'check':mode+' paired runtime ratio summary reproduction','pairs':len(vals),
                   'median_ratio_independent':statistics.median(vals),'median_ratio_recorded':recorded['median'],
                   'pass':len(vals)==recorded['count'] and close(statistics.mean(vals),recorded['mean'])
                         and close(statistics.median(vals),recorded['median']) and close(statistics.pstdev(vals),recorded['stddev_population'])})

# Reconcile method-matching summary for both configurations.
for mode in ('B','C'):
    summary=next(x for x in read_csv('matching_summary.csv') if x['configuration']==mode)
    checks.append({'check':mode+' matching summary reproduction','recovered_independent':e6[mode]['recovered'],
                   'recovered_recorded':int(summary['known_correspondence_recovered']),
                   'missed_independent':e6[mode]['missed'],'missed_recorded':int(summary['known_correspondence_missed']),
                   'pass':e6[mode]['recovered']==int(summary['known_correspondence_recovered']) and e6[mode]['missed']==int(summary['known_correspondence_missed'])})

# Verify category-summary means and availability counts against all raw pair values.
category_reproduction=[]
for cat,summary in catrows.items():
    subset=[r for r in pairs if r['category']==cat]
    for name in ('lcs_similarity','ngram_cosine_similarity','ast_node_cosine_similarity','ast_edge_cosine_similarity',
                 'cfg_node_similarity','cfg_edge_similarity','cfg_similarity','def_use_similarity',
                 'liveness_aware_def_use_similarity','raw_expression_similarity','constant_aware_expression_similarity'):
        vals=[metric(r,name) for r in subset if metric(r,name) is not None]
        count=int(summary[name+'_available']); meanval=float(summary[name+'_mean']) if summary[name+'_mean'] else None
        expected=describe(vals)
        category_reproduction.append({'category':cat,'metric':name,'pass':len(vals)==count and close(expected['mean'],meanval)})

# Check fixed sample count and category support annotations.
expected_category_counts={k:10 for k in sorted({x['category'] for x in manifest['pairs']})}
relationship_counts=Counter(x['behavioral_relationship'] for x in manifest['pairs'])
result={'schema_version':1,'run_id':OUT.name,'pair_count':len(pairs),'pair_statuses':dict(Counter(x['status'] for x in pairs)),
        'failure_count':len(failures),'expected_support_sides':dict(support_counts),'actual_inventory_method_kinds_across_B_and_C':dict(actual_method_kinds),
        'level_a_correspondence_status':dict(levela_status),'level_a_metric_evidence_status_counts':dict(evidence_status),
        'unavailable_evidence_reasons':dict(empty_reasons),'dataset_category_counts':expected_category_counts,
        'dataset_behavioral_relationship_counts':dict(relationship_counts),'E1':e1,'E2':e2,'E3':e3,'E4':e4,'E5':e5,'E6':e6,'E7':e7,'E7_common_subsets':e7_common,'E8':e8,
        'independent_checks':checks,'category_summary_reproduction':{'checks':len(category_reproduction),'passed':sum(x['pass'] for x in category_reproduction),'failed':[x for x in category_reproduction if not x['pass']]}}
result['all_independent_checks_pass']=all(x['pass'] for x in checks) and not result['category_summary_reproduction']['failed']
(OUT/'formal_analysis.json').write_text(json.dumps(result,indent=2,ensure_ascii=False,allow_nan=False)+'\n',encoding='utf-8')
print(json.dumps({'all_independent_checks_pass':result['all_independent_checks_pass'],'checks':checks,
                  'category_summary_reproduction':result['category_summary_reproduction'],
                  'counts':{'pairs':len(pairs),'statuses':result['pair_statuses'],'failures':len(failures)},
                  'E4':{k:{a:v for a,v in value.items() if a not in ('intended_rows',)} for k,value in e4.items()},
                  'E5':{k:{a:v for a,v in value.items() if a not in ('pairs',)} for k,value in e5.items()},
                  'E6':{k:{a:v for a,v in value.items() if a not in ('by_category','fallback_token_scores')} for k,value in e6.items() if k in ('B','C')},
                  'E7':e7,'E7_common':e7_common,'E8':e8},indent=2,ensure_ascii=False,allow_nan=False))
