# Findings

## Identifier normalization

For C02 renaming (n=10), RAW LCS/n-gram means were 0.699/0.163; GENERIC and CONSISTENT each averaged 1.0 on both. This is the measured lexical effect on these examples.

C01 formatting/comment pairs had RAW LCS/n-gram means 0.973/0.943, while both normalized modes averaged 1.0.

## CFG structure and dependence

Level A C07 equivalent rewrites averaged 0.750 combined CFG similarity, with AST node/edge means 0.984/0.935. Two C07 pairs had CFG similarity 1.0. C08 behaviorally different constants had CFG and AST node/edge means 1.0. C03 independent reordering retained def-use and live def-use mean 1.0; C06 changed dependencies had DU/live-DU means 0.750/0.640 while LCS/AST-node means were 0.995/0.999. C06-P07 is a collision: all Level A features score 1.0 despite a different-behavior label.

## Liveness and throwing computations

On paired C04 cases, def-use mean moved from 0.8797 to 1.0000, delta +0.1203; raw intended-statement decisions filtered pure dead computations in 10/10. For C09 the paired mean delta was 0; potentially throwing intended statements were retained 10/10 and incorrectly filtered 0/10. These observations cover these test inserts only.

## Constant-aware features

C05 raw expression mean was 0.0 and constant-aware mean 1.0, with 10/10 score increases and fold evidence. C08 had no mean change or fold events; C08-P07 nevertheless scored 1.0 on both expression metrics despite different constants and behavior.

## Automatic correspondence matching

Level B recovered 65/99 targets in TOKEN_ONLY and 75/99 in SEMANTIC_ASSISTED, recall 0.657 and 0.758. Semantic-assisted added 10 correct, zero incorrect fallback pairs. Both modes selected a non-target helper in C10-P03. Correspondence is not behavioral equivalence.

## Controlled behavioral discrimination

All 11 feature metrics had 60 positive and 30 negative available values; AUC used the same 90 pairs. Live DU AUC was 0.700 vs 0.637 DU; constant-aware expression AUC was 0.684 vs 0.596 raw. CFG combined AUC was 0.349, below .5. These are descriptive synthetic-set results, without significance tests or threshold fitting.

## Runtime and prepared comparison

Across 99 valid pairs, median of per-pair full-runtime medians was 0.905 ms (legacy), 4.001 ms (static TOKEN_ONLY), and 3.791 ms (static SEMANTIC_ASSISTED). Median paired full overhead ratios versus A were 4.491 for B/A and 4.319 for C/A. Prepared comparison medians were 0.245, 0.356, and 0.344 ms; these omit preparation and are not full API costs. No performance conclusion is drawn from the small difference between B and C.

E1–E5 method feature comparisons use design-supplied Level A correspondences; E6 is Level B automatic selection; E8 reports public-API and prepared comparison timing.
