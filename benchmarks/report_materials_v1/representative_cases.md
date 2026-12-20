# Representative measured dataset cases

Source excerpts are copied from the dataset files; evidence comes from the saved formal records.

## C02-P01

Relationship: equivalent_by_construction. Transformation: Consistent renaming of class, method, parameters, and locals, including loop-local names where present.

Legacy LCS 1.0000; n-gram 1.0000; AST node 1.0000; AST edge 1.0000. Level A evidence: {"cfg_similarity": 1.0, "def_use_similarity": 1.0, "liveness_aware_def_use_similarity": 1.0, "raw_expression_similarity": 1.0, "constant_aware_expression_similarity": 1.0}.

Source A (C02-P01_A.java):

        class C02P01A {
        int run(int a, int b, int c) {
    int total = a + b; return total * c;
        }
    }

Source B (C02-P01_B.java):

        class C02P01B {
        int execute(int left, int middle, int right) {
    int result = left + middle; return result * right;
        }
    }

**What this demonstrates:** Generic and consistent normalization align the renamed target under the design-supplied method correspondence; its recorded legacy token and AST scores are 1.0. This shows normalization on this pair, not semantic proof or general rename invariance.

**What it does not demonstrate:** Does not establish equivalence beyond its construction annotation or performance on arbitrary naming changes.
## C03-P01

Relationship: equivalent_by_construction. Transformation: Reorder independent initialized declarations while preserving the final expression and operand order.

Legacy LCS 0.8723; n-gram 0.9718; AST node 1.0000; AST edge 1.0000. Level A evidence: {"cfg_similarity": 0.7, "def_use_similarity": 1.0, "liveness_aware_def_use_similarity": 1.0, "raw_expression_similarity": 1.0, "constant_aware_expression_similarity": 1.0}.

Source A (C03-P01_A.java):

        class C03P01A {
        int run(int a, int b, int c) {;
            int p=a+2;
            int q=b*3;
            int r=c-4;
            return p+q+r;

        }
    }

Source B (C03-P01_B.java):

        class C03P01B {
        int run(int a, int b, int c) {;
            int r=c-4;
            int p=a+2;
            int q=b*3;
            return p+q+r;

        }
    }

**What this demonstrates:** Declaration reordering reduces LCS to 0.8723 while AST and both def-use similarities remain 1.0. This is evidence that these features tolerate this independent reorder.

**What it does not demonstrate:** Does not show every statement reorder is independent or harmless.
## C06-P07

Relationship: behaviorally_different. Transformation: Change a producer expression, returned operand order, or which local/input reaches a use while keeping a similar statement skeleton.

Legacy LCS 1.0000; n-gram 1.0000; AST node 1.0000; AST edge 1.0000. Level A evidence: {"cfg_similarity": 1.0, "def_use_similarity": 1.0, "liveness_aware_def_use_similarity": 1.0, "raw_expression_similarity": 1.0, "constant_aware_expression_similarity": 1.0}.

Source A (C06-P07_A.java):

        class C06P07A {
        int run(int a, int b, int c) {
    int x=a*2; int y=b*3; return x-y;
        }
    }

Source B (C06-P07_B.java):

        class C06P07B {
        int run(int a, int b, int c) {
    int x=a*2; int y=b*3; return y-x;
        }
    }

**What this demonstrates:** The pair is labeled behaviorally different, but its Level A CFG, def-use, liveness-aware def-use, raw expression, and constant-aware expression scores are all 1.0. It is a concrete feature collision.

**What it does not demonstrate:** Does not establish equivalence; the witness and ground-truth justification govern this constructed case.
## C04-P01

Relationship: equivalent_by_construction. Transformation: Insert unused local computation `a+b`.

Legacy LCS 0.8955; n-gram 0.9157; AST node 0.9919; AST edge 0.9592. Level A evidence: {"cfg_similarity": 0.6123724356957945, "def_use_similarity": 0.8728715609439696, "liveness_aware_def_use_similarity": 1.0, "raw_expression_similarity": 1.0, "constant_aware_expression_similarity": 1.0, "intended_filtering": [{"filtered": "True", "reason": "", "source_fragment": "int unused = a+b;", "classification": "eligible_pure_dead_filtered"}]}.

Source A (C04-P01_A.java):

        class C04P01A {
        int run(int a, int b, int c) {
    int x=a+1; return x+b;
        }
    }

Source B (C04-P01_B.java):

        class C04P01B {
        int run(int a, int b, int c) {
    int x=a+1; int unused = a+b; return x+b;
        }
    }

**What this demonstrates:** The inserted pure scalar value is unused and the intended-statement record says it was filtered; def-use rises from 0.8729 to 1.0 after liveness-aware projection.

**What it does not demonstrate:** Does not prove all dead statements are safe to remove or that source/analysis facts were altered.
## C09-P01

Relationship: behaviorally_different. Transformation: Insert dead local computation `10/a` which may divide or remainder by zero.

Legacy LCS 0.8679; n-gram 0.8340; AST node 0.9745; AST edge 0.9078. Level A evidence: {"cfg_similarity": 0.7071067811865475, "def_use_similarity": 0.8164965809277259, "liveness_aware_def_use_similarity": 0.8164965809277259, "raw_expression_similarity": 1.0, "constant_aware_expression_similarity": 1.0, "intended_filtering": [{"filtered": "False", "reason": "", "source_fragment": "int unused = 10/a;", "classification": "potentially_throwing_retained"}]}.

Source A (C09-P01_A.java):

        class C09P01A {
        int run(int a, int b, int c) {
    return a+b;
        }
    }

Source B (C09-P01_B.java):

        class C09P01B {
        int run(int a, int b, int c) {
    int unused = 10/a; return a+b;
        }
    }

**What this demonstrates:** The inserted 10/a evaluation is classified as potentially throwing and retained; the behavioral annotation records a divisor-zero witness causing an exception difference.

**What it does not demonstrate:** Does not establish complete exception handling for Java or that this inserted computation is harmless.
## C05-P01

Relationship: equivalent_by_construction. Transformation: Rewrite a local or literal-only int expression to its Java int32 constant result.

Legacy LCS 0.8627; n-gram 0.7591; AST node 0.9800; AST edge 0.9092. Level A evidence: {"cfg_similarity": 0.0, "def_use_similarity": 0.7071067811865475, "liveness_aware_def_use_similarity": 0.7071067811865475, "raw_expression_similarity": 0.0, "constant_aware_expression_similarity": 1.0}.

Source A (C05-P01_A.java):

        class C05P01A {
        int run(int a, int b, int c) {
    int k=4; return a+k;
        }
    }

Source B (C05-P01_B.java):

        class C05P01B {
        int run(int a, int b, int c) {
    return a+4;
        }
    }

**What this demonstrates:** The equivalent constant rewrite has raw expression similarity 0 and constant-aware similarity 1, with fold evidence on the relevant side.

**What it does not demonstrate:** Does not make equal constant-aware scores a general semantic-equivalence test.
## C07-P01

Relationship: equivalent_by_construction. Transformation: Change supported branch structure/predicate spelling or rewrite a bounded while loop as a basic for loop.

Legacy LCS 0.9333; n-gram 0.8824; AST node 0.9891; AST edge 0.9778. Level A evidence: {"cfg_similarity": 0.5833333333333334, "def_use_similarity": 0.4999999999999999, "liveness_aware_def_use_similarity": 0.4999999999999999, "raw_expression_similarity": 0.6666666666666667, "constant_aware_expression_similarity": 0.6666666666666667}.

Source A (C07-P01_A.java):

        class C07P01A {
        int run(int a, int b, int c) {
    if (a>0) return a; return 0;
        }
    }

Source B (C07-P01_B.java):

        class C07P01B {
        int run(int a, int b, int c) {
    if (a>=1) return a; return 0;
        }
    }

**What this demonstrates:** An equivalent supported control-flow rewrite has CFG combined similarity 0.5833 while AST node and edge similarities are 0.9891 and 0.9778.

**What it does not demonstrate:** Does not mean lower CFG similarity is a better match; the C07 category includes a range of CFG responses.
## C10-P03

Relationship: unspecified. Transformation: Exercise unsupported syntax, supported-vs-unsupported status, valid empty evidence, or intentional parse failure.

Legacy LCS 0.9577; n-gram 0.9349; AST node 0.9929; AST edge 0.9695. Level A evidence: {"selected_non_target": {"B": [{"method_a": {"index": 0, "signature": "helper(int)->int"}, "method_b": {"index": 0, "signature": "helper(int)->int"}, "token_score": 1.0, "admission_reason": "token_threshold", "corresponds_to_design_pair": false, "fallback_eligible": null, "fallback_evidence": null, "semantic_metrics": {"cfg_node_similarity": {"score": 1.0, "status": "available", "reason": null, "available": true}, "cfg_edge_similarity": {"score": 1.0, "status": "available", "reason": null, "available": true}, "cfg_similarity": {"score": 1.0, "status": "available", "reason": null, "available": true}, "def_use_similarity": {"score": 1.0, "status": "available", "reason": null, "available": true}, "liveness_aware_def_use_similarity": {"score": 1.0, "status": "available", "reason": null, "available": true}, "raw_expression_similarity": {"score": 1.0, "status": "available", "reason": null, "available": true}, "constant_aware_expression_similarity": {"score": 1.0, "status": "available", "reason": null, "available": true}}}], "C": [{"method_a": {"index": 0, "signature": "helper(int)->int"}, "method_b": {"index": 0, "signature": "helper(int)->int"}, "token_score": 1.0, "admission_reason": "token_threshold", "corresponds_to_design_pair": false, "fallback_eligible": null, "fallback_evidence": null, "semantic_metrics": {"cfg_node_similarity": {"score": 1.0, "status": "available", "reason": null, "available": true}, "cfg_edge_similarity": {"score": 1.0, "status": "available", "reason": null, "available": true}, "cfg_similarity": {"score": 1.0, "status": "available", "reason": null, "available": true}, "def_use_similarity": {"score": 1.0, "status": "available", "reason": null, "available": true}, "liveness_aware_def_use_similarity": {"score": 1.0, "status": "available", "reason": null, "available": true}, "raw_expression_similarity": {"score": 1.0, "status": "available", "reason": null, "available": true}, "constant_aware_expression_similarity": {"score": 1.0, "status": "available", "reason": null, "available": true}}}]}}.

Source A (C10-P03_A.java):

        class C10P03A {
        int helper(int x){ return x+1; }
        int run(int a,int b,int c) {
    return helper(a);
        }
    }

Source B (C10-P03_B.java):

        class C10P03B {
        int helper(int x){ return x+1; }
        int run(int a,int b,int c) {
    return a;
        }
    }

**What this demonstrates:** The file-level lexical similarities are high, but both automatic modes select helper(int)->int at token score 1.0 rather than the design-declared target method. This is a system-level non-target selection.

**What it does not demonstrate:** The source pair is unspecified behaviorally; it cannot establish whether the target methods are equivalent or different.
## C10-P09

Relationship: not_applicable. Transformation: Exercise unsupported syntax, supported-vs-unsupported status, valid empty evidence, or intentional parse failure.

Legacy LCS unavailable; n-gram unavailable; AST node unavailable; AST edge unavailable. Level A evidence: {"invalid_status": "invalid_input"}.

Source A (C10-P09_A.java):

        class C10P09A {
        int run(int a,int b,int c) {
    return a;
        }
    }

Source B (C10-P09_B.java):

        class C10P09B {
        int run(int a,int b,int c) {
    return a+;
        }
    }

**What this demonstrates:** The intentionally invalid input is preserved with invalid_input status and no semantic feature score.

**What it does not demonstrate:** No semantic ground truth or method similarity conclusion follows from invalid syntax.
## C08-P07

Relationship: behaviorally_different. Transformation: Change a behaviorally meaningful numeric constant while retaining a similar expression/control skeleton.

Legacy LCS 0.9667; n-gram 0.9167; AST node 1.0000; AST edge 1.0000. Level A evidence: {"cfg_similarity": 1.0, "def_use_similarity": 1.0, "liveness_aware_def_use_similarity": 1.0, "raw_expression_similarity": 1.0, "constant_aware_expression_similarity": 1.0}.

Source A (C08-P07_A.java):

        class C08P07A {
        int run(int a, int b, int c) {
    int x=a+10; return x-b;
        }
    }

Source B (C08-P07_B.java):

        class C08P07B {
        int run(int a, int b, int c) {
    int x=a+11; return x-b;
        }
    }

**What this demonstrates:** The pair is behaviorally different yet raw and constant-aware expression, CFG, and AST similarities are 1.0. It is an explicit expression-feature collision.

**What it does not demonstrate:** Does not imply equivalent behavior; changing meaningful constants can change outputs despite matching feature vectors.
