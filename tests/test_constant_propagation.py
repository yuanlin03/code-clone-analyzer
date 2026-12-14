from dataclasses import replace

import pytest

from codeclone.binding import extract_methods
from codeclone.cfg import NodeKind, build_cfg
from codeclone.constant_propagation import (
    INT_MIN, AbstractConstant, BooleanConstant, ConstantDomain,
    ConstantEnvironment, ConstantPropagationLimits, EvaluationStatus,
    IntConstant, UninitializedValue, UnknownValue,
    _entry_environment, _transfer, analyze_constant_propagation, evaluate_expression,
    validate_constant_propagation_result,
)
from codeclone.dataflow import DataflowLimits
from codeclone.ir import Binary, IntLiteral, SourceSpan, Unary
from codeclone.parser import parse_java
from codeclone.resources import ResourceLimitError


def prepare(source):
    method = extract_methods(parse_java(source), source)[0]
    cfg = build_cfg(method)
    return method, cfg, analyze_constant_propagation(method, cfg)


def variable(method, name):
    return next(item.id for item in method.variables if item.name == name)


def names(method, environment):
    return {item.name: environment.value_for(item.id) for item in method.variables}


def node_ids(cfg, kind):
    return tuple(node.id for node in cfg.nodes if node.kind is kind)


def expression_result(source, expression_index=0):
    method, cfg, result = prepare(source)
    observation = result.expression_observations[expression_index]
    return method, cfg, result, observation.evaluation


def test_environment_bottom_and_variable_lattice_joins_and_order():
    x, b = variable_id(0), variable_id(1)
    domain = ConstantDomain(((x, "int"), (b, "boolean")))
    bottom = domain.bottom
    env1 = ConstantEnvironment(True, ((x, IntConstant(3)), (b, BooleanConstant(True))))
    env2 = ConstantEnvironment(True, ((x, IntConstant(3)), (b, BooleanConstant(True))))
    assert domain.join(bottom, env1) == env1
    assert domain.join(env1, bottom) == env1
    assert domain.join(env1, env2) == env1
    assert domain.less_equal(bottom, env1)
    assert domain.less_equal(env1, env1)
    assert not domain.less_equal(env1, bottom)
    assert isinstance(domain.join(
        env1, ConstantEnvironment(True, ((x, IntConstant(4)), (b, BooleanConstant(True))))
    ).value_for(x), UnknownValue)
    assert isinstance(domain.join(
        env1, ConstantEnvironment(True, ((x, UninitializedValue("int")), (b, BooleanConstant(True))))
    ).value_for(x), UnknownValue)
    assert type(IntConstant(1)) is not type(BooleanConstant(True))
    assert domain.join(
        env1, ConstantEnvironment(True, ((x, IntConstant(3)), (b, BooleanConstant(False))))
    ).value_for(b) == UnknownValue("boolean")


def variable_id(index):
    from codeclone.ir import VariableId
    return VariableId(index)


def test_environment_join_is_associative_commutative_and_idempotent():
    x = variable_id(0)
    domain = ConstantDomain(((x, "int"),))
    values = [
        domain.bottom,
        ConstantEnvironment(True, ((x, IntConstant(1)),)),
        ConstantEnvironment(True, ((x, IntConstant(2)),)),
        ConstantEnvironment(True, ((x, UninitializedValue("int")),)),
        ConstantEnvironment(True, ((x, UnknownValue("int")),)),
    ]
    for a in values:
        assert domain.join(a, a) == a
        for b in values:
            assert domain.join(a, b) == domain.join(b, a)
            for c in values:
                assert domain.join(domain.join(a, b), c) == domain.join(a, domain.join(b, c))


def test_representative_transfer_is_monotone_and_bottom_preserving():
    method, cfg, _ = prepare("class C { int f(int a) { int x=a+2; return x; } }")
    domain = ConstantDomain(tuple((v.id, v.type_name) for v in method.variables))
    a, x = method.parameters[0], variable(method, "x")
    precise = ConstantEnvironment(True, ((a, IntConstant(1)), (x, UninitializedValue("int"))))
    less_precise = ConstantEnvironment(True, ((a, UnknownValue("int")), (x, UninitializedValue("int"))))
    declaration = cfg.nodes[node_ids(cfg, NodeKind.DECLARATION)[0]]
    precise_out = _transfer(declaration, precise, method, tuple((v.id, v.type_name) for v in method.variables))
    less_precise_out = _transfer(declaration, less_precise, method, tuple((v.id, v.type_name) for v in method.variables))
    assert domain.less_equal(precise, less_precise)
    assert precise_out.value_for(x) == IntConstant(3)
    assert less_precise_out.value_for(x) == UnknownValue("int")
    assert domain.less_equal(precise_out, less_precise_out)
    assert _transfer(declaration, domain.bottom, method,
                     tuple((v.id, v.type_name) for v in method.variables)) == domain.bottom


def test_typed_constants_and_entry_boundary_distinguish_parameters_from_locals():
    method, cfg, result = prepare("class C { int f(int p, boolean flag) { int x; return p; } }")
    entry = result.in_fact(cfg.entry_id)
    assert entry.value_for(method.parameters[0]) == UnknownValue("int")
    assert entry.value_for(method.parameters[1]) == UnknownValue("boolean")
    assert entry.value_for(variable(method, "x")) == UninitializedValue("int")
    assert result.out_fact(cfg.entry_id) == entry
    assert validate_constant_propagation_result(method, cfg, result)


def test_empty_method_propagates_reachable_empty_environment():
    method, cfg, result = prepare("class C { void f() {} }")
    assert method.variables == ()
    assert result.in_fact(cfg.entry_id) == ConstantEnvironment(True, ())
    assert all(result.in_facts[node].available for node in result.active_node_ids)
    assert result.expression_observations == ()


@pytest.mark.parametrize(("expression", "expected"), [
    ("true", BooleanConstant(True)), ("false", BooleanConstant(False)),
    ("2 + 3", IntConstant(5)), ("9 - 4", IntConstant(5)),
    ("6 * 7", IntConstant(42)), ("-7 / 3", IntConstant(-2)),
    ("-7 % 3", IntConstant(-1)), ("7 % -3", IntConstant(1)),
    ("2147483647 + 1", IntConstant(INT_MIN)),
    ("-2147483648 / -1", IntConstant(INT_MIN)),
    ("1 < 2", BooleanConstant(True)), ("2 >= 2", BooleanConstant(True)),
    ("3 == 3", BooleanConstant(True)), ("true != false", BooleanConstant(True)),
    ("!false", BooleanConstant(True)), ("5 & 3", IntConstant(1)),
    ("5 | 2", IntConstant(7)), ("5 ^ 1", IntConstant(4)),
    ("true & false", BooleanConstant(False)),
    ("0xffffffff", IntConstant(-1)), ("0b1010", IntConstant(10)),
    ("017", IntConstant(15)), ("0xFF_FF", IntConstant(65535)),
    ("-2147483648", IntConstant(INT_MIN)),
])
def test_java_scalar_evaluation_supported_constants(expression, expected):
    _, _, _, evaluation = expression_result(f"class C {{ int f() {{ return {expression}; }} }}")
    assert evaluation.value == expected
    assert evaluation.status is EvaluationStatus.NORMAL


def test_special_minimum_literal_has_no_spurious_invalid_diagnostic():
    _, _, result = prepare("class C { int f() { int x=-2147483648; return x; } }")
    assert not any(item.code == "invalid_int_literal" for item in result.diagnostics)
    assert any(item.evaluation.value == IntConstant(INT_MIN)
               for item in result.expression_observations)


@pytest.mark.parametrize(("expression", "status"), [
    ("1 / 0", EvaluationStatus.DEFINITELY_THROWING),
    ("1 % 0", EvaluationStatus.DEFINITELY_THROWING),
    ("2147483648", EvaluationStatus.INVALID),
])
def test_definitely_throwing_and_out_of_range_literals_are_not_constants(expression, status):
    _, _, _, evaluation = expression_result(f"class C {{ int f() {{ return {expression}; }} }}")
    assert isinstance(evaluation.value, UnknownValue)
    assert evaluation.status is status
    assert evaluation.diagnostics


def test_unknown_divisor_is_potentially_throwing_not_nonthrowing():
    _, _, _, evaluation = expression_result("class C { int f(int x) { return 1 / x; } }")
    assert evaluation.value == UnknownValue("int")
    assert evaluation.status is EvaluationStatus.MAY_THROW
    assert evaluation.potentially_throwing


def test_invalid_types_and_unsupported_shift_are_explicit():
    _, _, result, evaluation = expression_result("class C { int f() { return true + 1; } }")
    assert isinstance(evaluation.value, UnknownValue)
    assert evaluation.status is EvaluationStatus.INVALID
    assert any(d.code == "invalid_arithmetic_operands" for d in result.diagnostics)

    span = SourceSpan(0, 3, 1, 1, 0, 3)
    synthetic = Binary("<<", IntLiteral("1", span), IntLiteral("2", span), span)
    empty = ConstantEnvironment(True, ())
    unsupported = evaluate_expression(synthetic, empty)
    assert unsupported.status is EvaluationStatus.UNSUPPORTED
    assert unsupported.value == UnknownValue(None)
    assert unsupported.diagnostics[0].code == "unsupported_binary_operator"


def test_boolean_short_circuit_value_semantics_and_no_python_truthiness():
    source = "class C { boolean f() { return false && (1 / 0 == 0); } }"
    method = extract_methods(parse_java(source), source)[0]
    false_and_throw = evaluate_expression(method.body.statements[0].value,
                                           ConstantEnvironment(True, ()))
    assert false_and_throw.value == BooleanConstant(False)
    assert false_and_throw.status is EvaluationStatus.NORMAL
    source = "class C { boolean f() { return true || (1 / 0 == 0); } }"
    method = extract_methods(parse_java(source), source)[0]
    true_or_throw = evaluate_expression(method.body.statements[0].value,
                                        ConstantEnvironment(True, ()))
    assert true_or_throw.value == BooleanConstant(True)
    assert true_or_throw.status is EvaluationStatus.NORMAL
    source = "class C { boolean f() { return 1 && true; } }"
    method = extract_methods(parse_java(source), source)[0]
    invalid = evaluate_expression(method.body.statements[0].value,
                                  ConstantEnvironment(True, ()))
    assert invalid.status is EvaluationStatus.INVALID
    assert isinstance(invalid.value, UnknownValue)


def test_straight_line_constants_and_subexpression_observations():
    method, cfg, result = prepare(
        "class Example { int f(int x) { int a=2; int b=3; int c=a*b; return x+c; } }")
    a, b, c = (variable(method, name) for name in ("a", "b", "c"))
    declarations = node_ids(cfg, NodeKind.DECLARATION)
    ret = node_ids(cfg, NodeKind.RETURN)[0]
    assert result.out_fact(declarations[0]).value_for(a) == IntConstant(2)
    assert result.out_fact(declarations[1]).value_for(b) == IntConstant(3)
    assert result.out_fact(declarations[2]).value_for(c) == IntConstant(6)
    ret_values = [item.evaluation.value for item in result.expression_observations if item.node_id == ret]
    assert ret_values[0] == UnknownValue("int")
    assert any(isinstance(item.evaluation.value, IntConstant) and item.evaluation.value.value == 6
               for item in result.expression_observations)
    assert result.stats.worklist_pops == len(result.active_node_ids)


def test_same_and_different_constant_branch_merges():
    same_method, same_cfg, same = prepare(
        "class Example { int f(boolean a) { int x; if(a) { x=3; } else { x=3; } return x; } }")
    same_x = variable(same_method, "x")
    ret = node_ids(same_cfg, NodeKind.RETURN)[0]
    assert same.in_fact(ret).value_for(same_x) == IntConstant(3)

    diff_method, diff_cfg, diff = prepare(
        "class Example { int f(boolean a) { int x; if(a) { x=3; } else { x=5; } return x; } }")
    diff_x = variable(diff_method, "x")
    diff_ret = node_ids(diff_cfg, NodeKind.RETURN)[0]
    assert diff.in_fact(diff_ret).value_for(diff_x) == UnknownValue("int")

    literal_method, literal_cfg, literal = prepare(
        "class Example { int f() { int x; if(true) x=3; else x=5; return x; } }")
    literal_x = variable(literal_method, "x")
    literal_ret = node_ids(literal_cfg, NodeKind.RETURN)[0]
    # The ordinary solver does not prune the CFG's false edge for a known condition.
    assert literal.in_fact(literal_ret).value_for(literal_x) == UnknownValue("int")


def test_initialized_uninitialized_merge_does_not_become_a_constant():
    method, cfg, result = prepare(
        "class C { int f(boolean b) { int x; if(b) x=3; return x; } }")
    x = variable(method, "x")
    ret = node_ids(cfg, NodeKind.RETURN)[0]
    assert result.in_fact(ret).value_for(x) == UnknownValue("int")


def test_reassignment_compound_assignment_and_update_transfer():
    method, cfg, result = prepare(
        "class C { int f() { int x=4; x=x+1; x+=2; x++; x--; return x; } }")
    x = variable(method, "x")
    ret = node_ids(cfg, NodeKind.RETURN)[0]
    assert result.in_fact(ret).value_for(x) == IntConstant(7)


def test_constant_copy_and_reassignment_propagate_from_incoming_values():
    method, cfg, result = prepare(
        "class C { int f() { int x=8; int y=x; y=9; return y; } }")
    y = variable(method, "y")
    ret = node_ids(cfg, NodeKind.RETURN)[0]
    assert result.in_fact(ret).value_for(y) == IntConstant(9)
    y_declaration = node_ids(cfg, NodeKind.DECLARATION)[1]
    assert result.out_fact(y_declaration).value_for(y) == IntConstant(8)


def test_loop_carried_changing_value_becomes_unknown_and_invariant_stays_constant():
    method, cfg, result = prepare(
        "class C { int f(int n) { int x=0; int k=6; while(x<n) { x=x+1; } return x+k; } }")
    n, x, k = method.parameters[0], variable(method, "x"), variable(method, "k")
    condition = node_ids(cfg, NodeKind.LOOP_CONDITION)[0]
    ret = node_ids(cfg, NodeKind.RETURN)[0]
    assert result.in_fact(condition).value_for(x) == UnknownValue("int")
    assert result.in_fact(condition).value_for(k) == IntConstant(6)
    assert result.in_fact(condition).value_for(n) == UnknownValue("int")
    assert result.in_fact(ret).value_for(x) == UnknownValue("int")
    assert result.in_fact(ret).value_for(k) == IntConstant(6)
    assert result.stats.worklist_pops > len(result.active_node_ids)


def test_loop_invariant_constant_and_basic_for_loop():
    method, cfg, result = prepare(
        "class C { int f(int n) { int k=6; for(int i=0;i<n;i++) { k=k; } return k; } }")
    k = variable(method, "k")
    ret = node_ids(cfg, NodeKind.RETURN)[0]
    assert result.in_fact(ret).value_for(k) == IntConstant(6)


def test_loop_local_declaration_resets_value_each_iteration():
    method, cfg, result = prepare(
        "class C { int f(boolean b) { while(b) { int x=4; x++; } return 0; } }")
    x = variable(method, "x")
    declaration = node_ids(cfg, NodeKind.DECLARATION)[0]
    assert result.in_fact(declaration).value_for(x) == UnknownValue("int")
    assert result.out_fact(declaration).value_for(x) == IntConstant(4)


def test_short_circuit_condition_operands_are_observed_once_on_lowered_nodes():
    method, cfg, result = prepare(
        "class C { int f(boolean a, boolean b) { if(a && b) return 1; return 0; } }")
    conditions = node_ids(cfg, NodeKind.CONDITION)
    assert len(conditions) == 2
    observed = [(item.node_id, item.expression.span) for item in result.expression_observations
                if item.node_id in conditions]
    assert [node for node, _ in observed] == list(conditions)
    assert result.in_fact(cfg.entry_id).value_for(method.parameters[0]) == UnknownValue("boolean")


def test_early_return_unreachable_nodes_and_infinite_loop_availability():
    method, cfg, result = prepare(
        "class C { int f(int p) { return p; int x=3; } }")
    assert cfg.unreachable_node_ids
    assert all(not result.in_facts[node].available for node in result.unreachable_node_ids)

    method2, cfg2, result2 = prepare("class C { void f() { for(;;) { } } }")
    assert cfg2.exit_id in result2.unreachable_node_ids
    assert all(result2.in_facts[node].available for node in result2.active_node_ids)


def test_disjoint_same_spelled_variables_keep_distinct_constants():
    method, cfg, result = prepare(
        "class C { int f(boolean b) { if(b) { int x=1; } else { int x=2; } return 0; } }")
    xs = [item.id for item in method.variables if item.name == "x"]
    assert len(xs) == 2 and xs[0] != xs[1]
    declarations = node_ids(cfg, NodeKind.DECLARATION)
    assert result.out_fact(declarations[0]).value_for(xs[0]) == IntConstant(1)
    assert result.out_fact(declarations[1]).value_for(xs[1]) == IntConstant(2)


def test_converged_expression_observation_finds_constant_subexpression_under_unknown_parent():
    _, _, result = prepare(
        "class A { int f(int x) { int a=2; int b=3; return x+a*b; } }")
    root = next(item for item in result.expression_observations
                if isinstance(item.expression, Binary) and item.expression.operator == "+")
    product = next(item for item in result.expression_observations
                   if isinstance(item.expression, Binary) and item.expression.operator == "*")
    assert root.evaluation.value == UnknownValue("int")
    assert product.evaluation.value == IntConstant(6)


def test_copy_and_expression_observations_retain_constant_operand_for_clone_features():
    _, _, a = prepare("class A { int f(int x) { int c=6; return x+c; } }")
    _, _, b = prepare("class B { int g(int x) { return x+6; } }")
    assert any(item.evaluation.value == IntConstant(6) for item in a.expression_observations)
    assert any(item.evaluation.value == IntConstant(6) for item in b.expression_observations)


def test_uninitialized_reads_report_diagnostic_without_fabricating_a_constant():
    method, cfg, result = prepare("class C { int f() { int x; return x; } }")
    x = variable(method, "x")
    assert result.in_fact(node_ids(cfg, NodeKind.RETURN)[0]).value_for(x) == UninitializedValue("int")
    assert any(d.code == "uninitialized_value" for d in result.diagnostics)


def test_entry_unreachable_nodes_are_unavailable_and_do_not_affect_results():
    method, cfg, result = prepare("class C { int f() { return 1; int x=99; } }")
    assert cfg.unreachable_node_ids
    assert all(not result.in_facts[n].available and not result.out_facts[n].available
               for n in cfg.unreachable_node_ids)
    assert all(item.node_id not in cfg.unreachable_node_ids for item in result.expression_observations)


def test_fixed_point_validation_determinism_and_identity_checks():
    source = "class C { int f(int n) { int x=0; while(x<n) x++; return x; } }"
    method = extract_methods(parse_java(source), source)[0]
    cfg = build_cfg(method)
    first = analyze_constant_propagation(method, cfg)
    second = analyze_constant_propagation(method, cfg)
    assert first == second
    assert validate_constant_propagation_result(method, cfg, first)
    assert not validate_constant_propagation_result(method, cfg, replace(first, method_id=replace(method.id, index=99)))


def test_resource_limits_and_configuration_failures_are_explicit():
    source = "class C { int f() { int x=1+2; return x; } }"
    method = extract_methods(parse_java(source), source)[0]
    cfg = build_cfg(method)
    with pytest.raises(ResourceLimitError, match="observation limit"):
        analyze_constant_propagation(method, cfg,
            limits=ConstantPropagationLimits(max_expression_observations_per_method=1))
    with pytest.raises(ResourceLimitError, match="worklist operation"):
        analyze_constant_propagation(method, cfg,
            limits=ConstantPropagationLimits(dataflow=DataflowLimits(max_worklist_operations=1)))
    with pytest.raises(ValueError):
        ConstantPropagationLimits(max_expression_depth=0)


def test_unsupported_method_is_rejected_not_reported_as_complete():
    source = "class C { int f(int[] values) { return values[0]; } }"
    method = extract_methods(parse_java(source), source)[0]
    assert method.status == "unsupported"
    with pytest.raises(ValueError, match="unsupported"):
        analyze_constant_propagation(method, build_cfg(method))
