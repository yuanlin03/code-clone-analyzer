# Limitations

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
