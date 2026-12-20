# Result tables

Scores are similarities in [0,1]. Missing evidence is unavailable, not zero. E7 uses fixed threshold 0.50; standard deviations are population SD. Matching denominators exclude invalid C10-P09. E7 is controlled behavioral discrimination, not general clone classification.

## T1 Dataset composition and support

| Item | Count |
|---|---|
| Pairs | 100 |
| Source files | 200 |
| Template family IDs | 100 |
| Pairs per category | 10 each |
| Behavior: equivalent_by_construction | 60 |
| Behavior: behaviorally_different | 30 |
| Behavior: unspecified | 9 |
| Behavior: not_applicable | 1 |
| Source-side support: supported_scalar | 188 |
| Source-side support: unsupported_method | 9 |
| Source-side support: valid_empty_evidence | 2 |
| Source-side support: invalid_java | 1 |

## T2 E1 normalization

| Category | Mode | n | LCS mean | LCS median | N-gram mean | N-gram median |
|---|---|---|---|---|---|---|
| C01 | RAW | 10 | 0.9730 | 0.9730 | 0.9429 | 0.9429 |
| C01 | GENERIC | 10 | 1.0000 | 1.0000 | 1.0000 | 1.0000 |
| C01 | CONSISTENT | 10 | 1.0000 | 1.0000 | 1.0000 | 1.0000 |
| C02 | RAW | 10 | 0.6987 | 0.6991 | 0.1633 | 0.1381 |
| C02 | GENERIC | 10 | 1.0000 | 1.0000 | 1.0000 | 1.0000 |
| C02 | CONSISTENT | 10 | 1.0000 | 1.0000 | 1.0000 | 1.0000 |

## T3 E2/E3 structural and dependence

| Category | Relationship | Feature | Available n | Mean |
|---|---|---|---|---|
| C01 | equivalent | AST node | 10 | 1.0000 |
| C01 | equivalent | AST edge | 10 | 1.0000 |
| C01 | equivalent | CFG node | 10 | 1.0000 |
| C01 | equivalent | CFG edge | 10 | 1.0000 |
| C01 | equivalent | CFG combined | 10 | 1.0000 |
| C03 | equivalent | Token LCS | 10 | 0.9127 |
| C03 | equivalent | Token n-gram | 10 | 0.9834 |
| C03 | equivalent | AST node | 10 | 1.0000 |
| C03 | equivalent | AST edge | 10 | 1.0000 |
| C03 | equivalent | Def-use | 10 | 1.0000 |
| C03 | equivalent | Live def-use | 10 | 1.0000 |
| C06 | behaviorally different | Token LCS | 10 | 0.9947 |
| C06 | behaviorally different | Token n-gram | 10 | 0.9922 |
| C06 | behaviorally different | AST node | 10 | 0.9992 |
| C06 | behaviorally different | AST edge | 10 | 0.9972 |
| C06 | behaviorally different | Def-use | 10 | 0.7497 |
| C06 | behaviorally different | Live def-use | 10 | 0.6403 |
| C07 | equivalent | AST node | 10 | 0.9841 |
| C07 | equivalent | AST edge | 10 | 0.9346 |
| C07 | equivalent | CFG node | 10 | 0.8091 |
| C07 | equivalent | CFG edge | 10 | 0.6918 |
| C07 | equivalent | CFG combined | 10 | 0.7505 |
| C08 | behaviorally different | AST node | 10 | 1.0000 |
| C08 | behaviorally different | AST edge | 10 | 1.0000 |
| C08 | behaviorally different | CFG node | 10 | 1.0000 |
| C08 | behaviorally different | CFG edge | 10 | 1.0000 |
| C08 | behaviorally different | CFG combined | 10 | 1.0000 |

## T4 E4/E5 ablations

| Category | n | A mean | B mean | Paired delta | Up/same/down | Decision/fold evidence |
|---|---|---|---|---|---|---|
| C04 | 10 | 0.8797 | 1.0000 | 0.1203 | 10/0/0 | filtered 10/10; retained 0/10 |
| C09 | 10 | 0.7155 | 0.7155 | 0.0000 | 0/10/0 | filtered 0/10; retained 10/10; throwing incorrectly filtered 0/10 |
| C05 | 10 | 0.0000 | 1.0000 | 1.0000 | 10/0/0 | 10 fold events |
| C08 | 10 | 0.2333 | 0.2333 | 0.0000 | 0/10/0 | 0 fold events |

## T5 E6 matching

| Mode | Valid n | Recovered | Missed | Recall | Mean coverage | Correct fallback | Incorrect fallback |
|---|---|---|---|---|---|---|---|
| TOKEN_ONLY | 99 | 65 | 34 | 0.6566 | 0.6616 | 0 | 0 |
| SEMANTIC_ASSISTED | 99 | 75 | 24 | 0.7576 | 0.7626 | 10 | 0 |

## T5 supplementary category recall

| Category | Mode | n | Recovered | Missed | Recall |
|---|---|---|---|---|---|
| C01 | TOKEN_ONLY | 10 | 10 | 0 | 1.0000 |
| C02 | TOKEN_ONLY | 10 | 10 | 0 | 1.0000 |
| C03 | TOKEN_ONLY | 10 | 10 | 0 | 1.0000 |
| C04 | TOKEN_ONLY | 10 | 10 | 0 | 1.0000 |
| C05 | TOKEN_ONLY | 10 | 0 | 10 | 0.0000 |
| C06 | TOKEN_ONLY | 10 | 10 | 0 | 1.0000 |
| C07 | TOKEN_ONLY | 10 | 8 | 2 | 0.8000 |
| C08 | TOKEN_ONLY | 10 | 5 | 5 | 0.5000 |
| C09 | TOKEN_ONLY | 10 | 2 | 8 | 0.2000 |
| C10 | TOKEN_ONLY | 9 | 0 | 9 | 0.0000 |
| C01 | SEMANTIC_ASSISTED | 10 | 10 | 0 | 1.0000 |
| C02 | SEMANTIC_ASSISTED | 10 | 10 | 0 | 1.0000 |
| C03 | SEMANTIC_ASSISTED | 10 | 10 | 0 | 1.0000 |
| C04 | SEMANTIC_ASSISTED | 10 | 10 | 0 | 1.0000 |
| C05 | SEMANTIC_ASSISTED | 10 | 10 | 0 | 1.0000 |
| C06 | SEMANTIC_ASSISTED | 10 | 10 | 0 | 1.0000 |
| C07 | SEMANTIC_ASSISTED | 10 | 8 | 2 | 0.8000 |
| C08 | SEMANTIC_ASSISTED | 10 | 5 | 5 | 0.5000 |
| C09 | SEMANTIC_ASSISTED | 10 | 2 | 8 | 0.2000 |
| C10 | SEMANTIC_ASSISTED | 9 | 0 | 9 | 0.0000 |

## T6 E7 controlled discrimination

| Feature | Available +/− | AUC | TP/FP/TN/FN | P/R/F1 | Unavailable +/− |
|---|---|---|---|---|---|
| lcs_similarity | 60/30 | 0.4986 | 60/30/0/0 | 0.6667/1.0000/0.8000 | 0/0 |
| ngram_cosine_similarity | 60/30 | 0.5714 | 60/30/0/0 | 0.6667/1.0000/0.8000 | 0/0 |
| ast_node_cosine_similarity | 60/30 | 0.4983 | 60/30/0/0 | 0.6667/1.0000/0.8000 | 0/0 |
| ast_edge_cosine_similarity | 60/30 | 0.5006 | 60/30/0/0 | 0.6667/1.0000/0.8000 | 0/0 |
| cfg_node_similarity | 60/30 | 0.4739 | 50/30/0/10 | 0.6250/0.8333/0.7143 | 0/0 |
| cfg_edge_similarity | 60/30 | 0.3308 | 35/29/1/25 | 0.5469/0.5833/0.5645 | 0/0 |
| cfg_similarity | 60/30 | 0.3494 | 50/30/0/10 | 0.6250/0.8333/0.7143 | 0/0 |
| def_use_similarity | 60/30 | 0.6375 | 58/29/1/2 | 0.6667/0.9667/0.7891 | 0/0 |
| liveness_aware_def_use_similarity | 60/30 | 0.7003 | 58/29/1/2 | 0.6667/0.9667/0.7891 | 0/0 |
| raw_expression_similarity | 60/30 | 0.5956 | 50/19/11/10 | 0.7246/0.8333/0.7752 | 0/0 |
| constant_aware_expression_similarity | 60/30 | 0.6844 | 60/19/11/0 | 0.7595/1.0000/0.8633 | 0/0 |

## T7 E8 runtime

| Mode | Pairs | Full mean/median/SD ms | Prepared mean/median/SD ms |
|---|---|---|---|
| A | 99 | 0.922/0.905/0.313 | 0.270/0.245/0.123 |
| B | 99 | 4.067/4.001/1.291 | 0.369/0.356/0.129 |
| C | 99 | 3.921/3.791/1.258 | 0.368/0.344/0.117 |

## T7 supplementary paired ratios

| Comparison | Kind | n | Mean ratio | Median paired ratio | Population SD |
|---|---|---|---|---|---|
| B/A | full | 99 | 4.5966 | 4.4910 | 1.2917 |
| B/A | prepared | 99 | 1.4814 | 1.4133 | 0.4374 |
| C/A | full | 99 | 4.4291 | 4.3191 | 1.2646 |
| C/A | prepared | 99 | 1.4889 | 1.4149 | 0.4184 |

## T8 Representative limitations/cases

| Pair | Relationship | Transformation | LCS | DU | Live DU | Raw expr | Const expr |
|---|---|---|---|---|---|---|---|
| C02-P01 | equivalent_by_construction | Consistent renaming of class, method, parameters, and locals, inc | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 1.0000 |
| C03-P01 | equivalent_by_construction | Reorder independent initialized declarations while preserving the | 0.8723 | 1.0000 | 1.0000 | 1.0000 | 1.0000 |
| C06-P07 | behaviorally_different | Change a producer expression, returned operand order, or which lo | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 1.0000 |
| C04-P01 | equivalent_by_construction | Insert unused local computation `a+b`. | 0.8955 | 0.8729 | 1.0000 | 1.0000 | 1.0000 |
| C09-P01 | behaviorally_different | Insert dead local computation `10/a` which may divide or remainde | 0.8679 | 0.8165 | 0.8165 | 1.0000 | 1.0000 |
| C05-P01 | equivalent_by_construction | Rewrite a local or literal-only int expression to its Java int32  | 0.8627 | 0.7071 | 0.7071 | 0.0000 | 1.0000 |
| C07-P01 | equivalent_by_construction | Change supported branch structure/predicate spelling or rewrite a | 0.9333 | 0.5000 | 0.5000 | 0.6667 | 0.6667 |
| C10-P03 | unspecified | Exercise unsupported syntax, supported-vs-unsupported status, val | 0.9577 | unavailable | unavailable | unavailable | unavailable |
| C10-P09 | not_applicable | Exercise unsupported syntax, supported-vs-unsupported status, val | unavailable | unavailable | unavailable | unavailable | unavailable |
| C08-P07 | behaviorally_different | Change a behaviorally meaningful numeric constant while retaining | 0.9667 | 1.0000 | 1.0000 | 1.0000 | 1.0000 |
