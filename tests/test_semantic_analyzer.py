from codeclone.binding import extract_methods
from codeclone.cfg import CFGLimits
from codeclone.parser import parse_java
from codeclone.semantic_analyzer import (
    SemanticLimits, compare_semantic_methods, prepare_semantic_method,
)
from codeclone.def_use import DefUseLimits
from codeclone.semantic_features import EvidenceStatus


def method(source):
    return extract_methods(parse_java(source), source)[0]


def test_preparation_builds_and_retains_shared_analysis_artifacts():
    prepared = prepare_semantic_method(method("class A { int f(int x) { return x+1; } }"))
    assert prepared.available
    assert prepared.cfg.method_id == prepared.method_id
    assert prepared.reaching_definitions.method_id == prepared.method_id
    assert prepared.def_use.method_id == prepared.method_id
    assert prepared.reaching_definitions.stats == prepared.reaching_definitions.solver_result.stats


def test_unsupported_method_is_not_an_empty_success():
    prepared = prepare_semantic_method(method("class A { int f(int x) { return this.x; } }"))
    assert prepared.status is EvidenceStatus.UNSUPPORTED
    assert prepared.cfg is None and prepared.def_use_features is None
    assert prepared.diagnostics


def test_resource_failure_is_explicit_and_has_no_partial_artifacts():
    source = "class A { int f(int x) { int y=x+1; return y; } }"
    prepared = prepare_semantic_method(method(source),
                                       limits=SemanticLimits(cfg=CFGLimits(max_nodes=2)))
    assert prepared.status is EvidenceStatus.RESOURCE_LIMIT
    assert prepared.cfg is None and prepared.reaching_definitions is None


def test_comparison_with_unavailable_analysis_returns_unavailable_metrics():
    good = prepare_semantic_method(method("class A { int f(int x) { return x; } }"))
    bad = prepare_semantic_method(method("class B { int f(int x) { return this.x; } }"))
    compared = compare_semantic_methods(good, bad)
    assert compared.cfg_similarity.status is EvidenceStatus.UNSUPPORTED
    assert compared.cfg_similarity.score is None
    assert compared.def_use_similarity.status is EvidenceStatus.UNSUPPORTED


def test_invalid_method_and_cfg_identity_is_rejected():
    a = prepare_semantic_method(method("class A { int f(int x) { return x; } }"))
    b = prepare_semantic_method(method("class B { int g() { return 0; } int f(int x) { return x; } }"))
    # Public result records are immutable, but callers can construct invalid
    # values; comparison refuses artifacts from a different method identity.
    with pytest.raises(ValueError, match="identities"):
        compare_semantic_methods(replace(a, cfg=b.cfg), b)


def test_def_use_resource_limit_does_not_return_partial_preparation():
    source = "class A { int f(int x) { return x+x; } }"
    prepared = prepare_semantic_method(method(source),
        limits=SemanticLimits(def_use=DefUseLimits(max_edges_per_method=1)))
    assert prepared.status is EvidenceStatus.RESOURCE_LIMIT
    assert prepared.cfg is None and prepared.def_use is None
from dataclasses import replace

import pytest
