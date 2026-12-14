"""Finite-height, intraprocedural constant propagation for scalar Java IR."""

from dataclasses import dataclass
from enum import Enum
import re
from typing import Mapping, TypeAlias

from .cfg import CFGNode, ControlFlowGraph, NodeKind, validate_cfg
from .dataflow import (
    AbstractDomain, AnalysisDirection, DataflowLimits, DataflowProblem,
    DataflowResult, DataflowStats, solve_dataflow, validate_dataflow_result,
)
from .ir import (
    Assignment, Binary, BooleanLiteral, Break, Continue, Declaration,
    Diagnostic, Empty, Expression, ExpressionStatement, IntLiteral,
    MethodIR, MethodId, Parenthesized, Return, SourceSpan, Unary, Update,
    Variable, VariableId, VariableRef,
)
from .reaching_definitions import _cfg_signature
from .resources import ResourceLimitError


INT_MIN = -(2 ** 31)
INT_MAX = 2 ** 31 - 1
UINT_MASK = 2 ** 32 - 1


@dataclass(frozen=True, slots=True)
class IntConstant:
    value: int

    def __post_init__(self):
        if isinstance(self.value, bool) or not isinstance(self.value, int):
            raise TypeError("IntConstant requires an int, not bool")
        if not INT_MIN <= self.value <= INT_MAX:
            raise ValueError("IntConstant must be a signed 32-bit Java int")


@dataclass(frozen=True, slots=True)
class BooleanConstant:
    value: bool

    def __post_init__(self):
        if not isinstance(self.value, bool):
            raise TypeError("BooleanConstant requires bool")


@dataclass(frozen=True, slots=True)
class UnknownValue:
    """Reachable but not known exactly; type is fixed when known."""

    type_name: str | None


@dataclass(frozen=True, slots=True)
class UninitializedValue:
    """No initialized value is known on this abstract path."""

    type_name: str


AbstractConstant: TypeAlias = IntConstant | BooleanConstant | UnknownValue | UninitializedValue


@dataclass(frozen=True, slots=True)
class ConstantEnvironment:
    """Immutable reachable environment; `reachable=False` is lattice bottom."""

    reachable: bool
    values: tuple[tuple[VariableId, AbstractConstant], ...] = ()

    def __post_init__(self):
        if not isinstance(self.reachable, bool):
            raise TypeError("environment reachable flag must be bool")
        if not isinstance(self.values, tuple):
            raise TypeError("environment values must be an immutable tuple")
        ids = tuple(ident for ident, _ in self.values)
        if ids != tuple(sorted(set(ids), key=lambda ident: ident.index)):
            raise ValueError("environment VariableIds must be unique and sorted")
        if not self.reachable and self.values:
            raise ValueError("environment bottom cannot contain variable values")

    def value_for(self, variable: VariableId) -> AbstractConstant:
        if not self.reachable:
            raise ValueError("environment bottom has no variable values")
        for ident, value in self.values:
            if ident == variable:
                return value
        raise KeyError(variable)


ENVIRONMENT_BOTTOM = ConstantEnvironment(False)


class EvaluationStatus(str, Enum):
    NORMAL = "normal"
    MAY_BE_UNINITIALIZED = "may_be_uninitialized"
    MAY_THROW = "may_throw"
    DEFINITELY_THROWING = "definitely_throwing"
    INVALID = "invalid"
    UNSUPPORTED = "unsupported"


@dataclass(frozen=True, slots=True)
class EvaluationResult:
    value: AbstractConstant
    status: EvaluationStatus
    diagnostics: tuple[Diagnostic, ...] = ()

    @property
    def potentially_throwing(self) -> bool:
        return self.status in {EvaluationStatus.MAY_THROW, EvaluationStatus.DEFINITELY_THROWING}


@dataclass(frozen=True, slots=True)
class ExpressionObservation:
    node_id: int
    occurrence_index: int
    expression: Expression
    evaluation: EvaluationResult

    @property
    def span(self) -> SourceSpan:
        return self.expression.span


@dataclass(frozen=True, slots=True)
class ConstantPropagationLimits:
    max_expression_observations_per_method: int = 20_000
    max_expression_depth: int = 256
    dataflow: DataflowLimits = DataflowLimits()

    def __post_init__(self):
        for name in ("max_expression_observations_per_method", "max_expression_depth"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                raise ValueError(f"{name} must be a positive integer")
        if self.max_expression_depth > 256:
            raise ValueError("max_expression_depth cannot exceed the binding IR depth limit (256)")


@dataclass(frozen=True, slots=True)
class ConstantDomain:
    """Method-specific finite product lattice over a fixed variable universe."""

    variable_types: tuple[tuple[VariableId, str], ...]

    def __post_init__(self):
        if not isinstance(self.variable_types, tuple):
            raise TypeError("variable_types must be an immutable tuple")
        ids = tuple(ident for ident, _ in self.variable_types)
        if ids != tuple(sorted(set(ids), key=lambda ident: ident.index)):
            raise ValueError("domain VariableIds must be unique and sorted")
        if any(type_name not in {"int", "boolean"} for _, type_name in self.variable_types):
            raise ValueError("constant domain supports only int and boolean variables")

    @property
    def bottom(self) -> ConstantEnvironment:
        return ENVIRONMENT_BOTTOM

    def join(self, left: ConstantEnvironment,
             right: ConstantEnvironment) -> ConstantEnvironment:
        if not left.reachable:
            return right
        if not right.reachable:
            return left
        left_values, right_values = dict(left.values), dict(right.values)
        joined = tuple(
            (ident, _join_value(left_values[ident], right_values[ident], type_name))
            for ident, type_name in self.variable_types
        )
        return ConstantEnvironment(True, joined)

    def less_equal(self, left: ConstantEnvironment,
                   right: ConstantEnvironment) -> bool:
        if not left.reachable:
            return True
        if not right.reachable:
            return False
        left_values, right_values = dict(left.values), dict(right.values)
        return all(_value_leq(left_values[ident], right_values[ident])
                   and _abstract_type(left_values[ident]) in {None, type_name}
                   and _abstract_type(right_values[ident]) in {None, type_name}
                   for ident, type_name in self.variable_types)

    def abstract_domain(self) -> AbstractDomain[ConstantEnvironment]:
        return AbstractDomain(self.bottom, self.join,
                              less_equal=self.less_equal,
                              fact_size=lambda env: len(env.values))


@dataclass(frozen=True, slots=True)
class ConstantPropagationResult:
    method_id: MethodId
    cfg_signature: tuple[object, ...]
    variable_universe: tuple[VariableId, ...]
    variable_types: tuple[tuple[VariableId, str], ...]
    solver_result: DataflowResult[ConstantEnvironment]
    expression_observations: tuple[ExpressionObservation, ...]
    diagnostics: tuple[Diagnostic, ...]

    @property
    def in_facts(self):
        return self.solver_result.in_facts

    @property
    def out_facts(self):
        return self.solver_result.out_facts

    @property
    def active_node_ids(self) -> tuple[int, ...]:
        return self.solver_result.active_node_ids

    @property
    def unreachable_node_ids(self) -> tuple[int, ...]:
        return self.solver_result.unreachable_node_ids

    @property
    def stats(self) -> DataflowStats:
        return self.solver_result.stats

    @property
    def converged(self) -> bool:
        return self.solver_result.converged

    def in_fact(self, node_id: int) -> ConstantEnvironment:
        return self.solver_result.in_fact(node_id)

    def out_fact(self, node_id: int) -> ConstantEnvironment:
        return self.solver_result.out_fact(node_id)

    def expression_values(self, *, known_only: bool = False) -> tuple[ExpressionObservation, ...]:
        if not known_only:
            return self.expression_observations
        return tuple(item for item in self.expression_observations
                     if isinstance(item.evaluation.value, (IntConstant, BooleanConstant)))


def _join_value(left: AbstractConstant, right: AbstractConstant,
                type_name: str) -> AbstractConstant:
    if left == right:
        return left
    # Different constants, or a value that may be uninitialized on one path,
    # conservatively join to typed Unknown. Uninitialized is not join identity.
    return UnknownValue(type_name)


def _value_leq(left: AbstractConstant, right: AbstractConstant) -> bool:
    if left == right:
        return True
    return isinstance(right, UnknownValue) and _abstract_type(left) == right.type_name


def _abstract_type(value: AbstractConstant) -> str | None:
    if isinstance(value, IntConstant):
        return "int"
    if isinstance(value, BooleanConstant):
        return "boolean"
    if isinstance(value, (UnknownValue, UninitializedValue)):
        return value.type_name
    return None


def _wrap_int(value: int) -> int:
    return ((value + 2 ** 31) & UINT_MASK) - 2 ** 31


def _int_type(value: AbstractConstant) -> bool:
    return isinstance(value, IntConstant) or (
        isinstance(value, (UnknownValue, UninitializedValue)) and value.type_name == "int"
    )


def _boolean_type(value: AbstractConstant) -> bool:
    return isinstance(value, BooleanConstant) or (
        isinstance(value, (UnknownValue, UninitializedValue)) and value.type_name == "boolean"
    )


def _unknown(type_name: str | None) -> UnknownValue:
    return UnknownValue(type_name)


def _status_rank(status: EvaluationStatus) -> int:
    return {
        EvaluationStatus.NORMAL: 0,
        EvaluationStatus.MAY_BE_UNINITIALIZED: 1,
        EvaluationStatus.MAY_THROW: 2,
        EvaluationStatus.DEFINITELY_THROWING: 3,
        EvaluationStatus.INVALID: 4,
        EvaluationStatus.UNSUPPORTED: 5,
    }[status]


def _combine_status(*statuses: EvaluationStatus) -> EvaluationStatus:
    return max(statuses, key=_status_rank, default=EvaluationStatus.NORMAL)


def _combine_diagnostics(*results: EvaluationResult) -> tuple[Diagnostic, ...]:
    seen: set[tuple[str, SourceSpan, str]] = set()
    output = []
    for result in results:
        for diagnostic in result.diagnostics:
            key = (diagnostic.code, diagnostic.span, diagnostic.message)
            if key not in seen:
                seen.add(key)
                output.append(diagnostic)
    return tuple(output)


def _diag(code: str, message: str, span: SourceSpan) -> tuple[Diagnostic, ...]:
    return (Diagnostic(code, message, span),)


def _literal_integer(expression: IntLiteral) -> EvaluationResult:
    spelling = expression.spelling
    # Long suffixes and other numeric categories are outside this int-only IR.
    if spelling.endswith(("l", "L")):
        return EvaluationResult(UnknownValue("int"), EvaluationStatus.UNSUPPORTED,
                               _diag("unsupported_integer_literal", "long-suffixed integer literal is unsupported", expression.span))
    if spelling.startswith(("0x", "0X")):
        valid = re.fullmatch(r"0[xX][0-9a-fA-F](?:_*[0-9a-fA-F])*", spelling) is not None
    elif spelling.startswith(("0b", "0B")):
        valid = re.fullmatch(r"0[bB][01](?:_*[01])*", spelling) is not None
    elif len(spelling) > 1 and spelling.startswith("0"):
        valid = re.fullmatch(r"0_*[0-7](?:_*[0-7])*", spelling) is not None
    else:
        valid = re.fullmatch(r"(?:0|[1-9](?:_*[0-9])*)", spelling) is not None
    if not valid:
        return EvaluationResult(UnknownValue("int"), EvaluationStatus.INVALID,
                               _diag("invalid_int_literal", f"integer literal {spelling!r} is outside supported Java int syntax/range", expression.span))
    clean = spelling.replace("_", "")
    try:
        if clean.lower().startswith("0x"):
            raw = int(clean[2:], 16)
            if raw > UINT_MASK:
                raise ValueError
            value = raw if raw <= INT_MAX else raw - 2 ** 32
        elif clean.lower().startswith("0b"):
            raw = int(clean[2:], 2)
            if raw > UINT_MASK:
                raise ValueError
            value = raw if raw <= INT_MAX else raw - 2 ** 32
        elif len(clean) > 1 and clean.startswith("0"):
            raw = int(clean, 8)
            if raw > UINT_MASK:
                raise ValueError
            value = raw if raw <= INT_MAX else raw - 2 ** 32
        else:
            raw = int(clean, 10)
            if raw > INT_MAX:
                raise ValueError
            value = raw
    except ValueError:
        return EvaluationResult(UnknownValue("int"), EvaluationStatus.INVALID,
                               _diag("invalid_int_literal", f"integer literal {spelling!r} is outside supported Java int syntax/range", expression.span))
    return EvaluationResult(IntConstant(value), EvaluationStatus.NORMAL)


def evaluate_expression(
    expression: Expression,
    environment: ConstantEnvironment,
    *,
    variable_types: Mapping[VariableId, str] | tuple[tuple[VariableId, str], ...] | None = None,
) -> EvaluationResult:
    """Evaluate a supported side-effect-free expression abstractly.

    An environment bottom stays unknown rather than manufacturing a value.
    Typed constants are immutable and Java `int` arithmetic is explicitly
    signed 32-bit arithmetic.
    """
    types = dict(variable_types or ())

    def evaluate(expr: Expression) -> EvaluationResult:
        if not environment.reachable:
            return EvaluationResult(UnknownValue(None), EvaluationStatus.NORMAL)
        if isinstance(expr, IntLiteral):
            return _literal_integer(expr)
        if isinstance(expr, BooleanLiteral):
            return EvaluationResult(BooleanConstant(expr.value), EvaluationStatus.NORMAL)
        if isinstance(expr, VariableRef):
            try:
                value = environment.value_for(expr.variable)
            except KeyError:
                return EvaluationResult(UnknownValue(types.get(expr.variable)), EvaluationStatus.UNSUPPORTED,
                                       _diag("unknown_variable_id", "expression references a variable outside the environment", expr.span))
            if isinstance(value, UninitializedValue):
                return EvaluationResult(UnknownValue(value.type_name), EvaluationStatus.MAY_BE_UNINITIALIZED,
                                       _diag("uninitialized_value", "variable may be read before an initialized value is available", expr.span))
            return EvaluationResult(value, EvaluationStatus.NORMAL)
        if isinstance(expr, Parenthesized):
            return evaluate(expr.expression)
        if isinstance(expr, Unary):
            # Java permits decimal 2147483648 only as the direct operand of
            # unary minus, yielding Integer.MIN_VALUE.
            if (expr.operator == "-" and isinstance(expr.operand, IntLiteral)
                    and expr.operand.spelling.replace("_", "") == "2147483648"):
                return EvaluationResult(IntConstant(INT_MIN), EvaluationStatus.NORMAL)
            operand = evaluate(expr.operand)
            value = operand.value
            if expr.operator == "!":
                if not _boolean_type(value):
                    return EvaluationResult(UnknownValue("boolean"), EvaluationStatus.INVALID,
                                           operand.diagnostics + _diag("invalid_boolean_operand", "logical negation requires a boolean operand", expr.span))
                out = BooleanConstant(not value.value) if isinstance(value, BooleanConstant) else UnknownValue("boolean")
            elif expr.operator in {"+", "-"}:
                if not _int_type(value):
                    return EvaluationResult(UnknownValue("int"), EvaluationStatus.INVALID,
                                           operand.diagnostics + _diag("invalid_integer_operand", "unary arithmetic requires an int operand", expr.span))
                if isinstance(value, IntConstant):
                    out = IntConstant(value.value if expr.operator == "+" else _wrap_int(-value.value))
                else:
                    out = UnknownValue("int")
            else:
                return EvaluationResult(UnknownValue(None), EvaluationStatus.UNSUPPORTED,
                                       operand.diagnostics + _diag("unsupported_unary_operator", f"unsupported unary operator {expr.operator!r}", expr.span))
            return EvaluationResult(out, operand.status, operand.diagnostics)
        if isinstance(expr, Binary):
            left = evaluate(expr.left)
            # Short-circuit is represented here for reusable evaluator callers;
            # CFG-lowered if/while conditions normally observe separate nodes.
            if expr.operator == "&&" and isinstance(left.value, BooleanConstant) and not left.value.value:
                return EvaluationResult(BooleanConstant(False), left.status, left.diagnostics)
            if expr.operator == "||" and isinstance(left.value, BooleanConstant) and left.value.value:
                return EvaluationResult(BooleanConstant(True), left.status, left.diagnostics)
            right = evaluate(expr.right)
            diagnostics = _combine_diagnostics(left, right)
            status = _combine_status(left.status, right.status)
            lval, rval, op = left.value, right.value, expr.operator

            if op in {"+", "-", "*", "/", "%"}:
                if not (_int_type(lval) and _int_type(rval)):
                    return EvaluationResult(UnknownValue("int"), EvaluationStatus.INVALID,
                                           diagnostics + _diag("invalid_arithmetic_operands", f"operator {op} requires int operands", expr.span))
                if op in {"/", "%"} and isinstance(rval, IntConstant) and rval.value == 0:
                    return EvaluationResult(UnknownValue("int"), EvaluationStatus.DEFINITELY_THROWING,
                                           diagnostics + _diag("constant_division_by_zero", "integer division or remainder by zero definitely throws", expr.span))
                if op in {"/", "%"} and not isinstance(rval, IntConstant):
                    status = _combine_status(status, EvaluationStatus.MAY_THROW)
                if isinstance(lval, IntConstant) and isinstance(rval, IntConstant) and not (
                        op in {"/", "%"} and rval.value == 0):
                    a, b = lval.value, rval.value
                    if op == "+": result = a + b
                    elif op == "-": result = a - b
                    elif op == "*": result = a * b
                    else:
                        quotient = abs(a) // abs(b)
                        if (a < 0) != (b < 0):
                            quotient = -quotient
                        if op == "/": result = quotient
                        else: result = a - quotient * b
                    out = IntConstant(_wrap_int(result))
                else:
                    out = UnknownValue("int")
                return EvaluationResult(out, status, diagnostics)

            if op in {"<", "<=", ">", ">="}:
                if not (_int_type(lval) and _int_type(rval)):
                    return EvaluationResult(UnknownValue("boolean"), EvaluationStatus.INVALID,
                                           diagnostics + _diag("invalid_comparison_operands", f"operator {op} requires int operands", expr.span))
                if isinstance(lval, IntConstant) and isinstance(rval, IntConstant):
                    out = BooleanConstant({"<": lval.value < rval.value,
                                           "<=": lval.value <= rval.value,
                                           ">": lval.value > rval.value,
                                           ">=": lval.value >= rval.value}[op])
                else:
                    out = UnknownValue("boolean")
                return EvaluationResult(out, status, diagnostics)

            if op in {"==", "!="}:
                compatible = ((_int_type(lval) and _int_type(rval))
                              or (_boolean_type(lval) and _boolean_type(rval)))
                if not compatible:
                    return EvaluationResult(UnknownValue("boolean"), EvaluationStatus.INVALID,
                                           diagnostics + _diag("invalid_equality_operands", "equality operands must have the same supported scalar type", expr.span))
                if isinstance(lval, (IntConstant, BooleanConstant)) and type(lval) is type(rval):
                    equal = lval.value == rval.value
                    out = BooleanConstant(equal if op == "==" else not equal)
                else:
                    out = UnknownValue("boolean")
                return EvaluationResult(out, status, diagnostics)

            if op in {"&&", "||"}:
                if not (_boolean_type(lval) and _boolean_type(rval)):
                    return EvaluationResult(UnknownValue("boolean"), EvaluationStatus.INVALID,
                                           diagnostics + _diag("invalid_boolean_operands", f"operator {op} requires boolean operands", expr.span))
                if isinstance(lval, BooleanConstant) and isinstance(rval, BooleanConstant):
                    out = BooleanConstant(lval.value and rval.value if op == "&&" else lval.value or rval.value)
                elif op == "&&" and isinstance(rval, BooleanConstant) and not rval.value:
                    out = BooleanConstant(False)
                elif op == "||" and isinstance(rval, BooleanConstant) and rval.value:
                    out = BooleanConstant(True)
                else:
                    out = UnknownValue("boolean")
                return EvaluationResult(out, status, diagnostics)

            if op in {"&", "|", "^"}:
                if _int_type(lval) and _int_type(rval):
                    if isinstance(lval, IntConstant) and isinstance(rval, IntConstant):
                        result = {"&": lval.value & rval.value,
                                  "|": lval.value | rval.value,
                                  "^": lval.value ^ rval.value}[op]
                        out = IntConstant(_wrap_int(result))
                    else:
                        out = UnknownValue("int")
                elif _boolean_type(lval) and _boolean_type(rval):
                    if isinstance(lval, BooleanConstant) and isinstance(rval, BooleanConstant):
                        result = {"&": lval.value and rval.value,
                                  "|": lval.value or rval.value,
                                  "^": lval.value != rval.value}[op]
                        out = BooleanConstant(result)
                    else:
                        out = UnknownValue("boolean")
                else:
                    return EvaluationResult(UnknownValue(None), EvaluationStatus.INVALID,
                                           diagnostics + _diag("invalid_bitwise_operands", f"operator {op} requires two int or two boolean operands", expr.span))
                return EvaluationResult(out, status, diagnostics)

            return EvaluationResult(UnknownValue(None), EvaluationStatus.UNSUPPORTED,
                                   diagnostics + _diag("unsupported_binary_operator", f"unsupported binary operator {op!r}", expr.span))
        return EvaluationResult(UnknownValue(None), EvaluationStatus.UNSUPPORTED,
                               _diag("unsupported_expression", f"unsupported expression IR {type(expr).__name__}", getattr(expr, "span", SourceSpan(0, 0, 1, 1, 0, 0))))

    return evaluate(expression)


def _variable_type_map(method: MethodIR) -> tuple[tuple[VariableId, str], ...]:
    return tuple((variable.id, variable.type_name) for variable in method.variables)


def _entry_environment(method: MethodIR) -> ConstantEnvironment:
    parameter_ids = set(method.parameters)
    values = []
    for variable in method.variables:
        value: AbstractConstant = (UnknownValue(variable.type_name)
                                   if variable.id in parameter_ids
                                   else UninitializedValue(variable.type_name))
        values.append((variable.id, value))
    return ConstantEnvironment(True, tuple(values))


def _assigned_value(evaluation: EvaluationResult, target_type: str,
                    span: SourceSpan) -> tuple[AbstractConstant, tuple[Diagnostic, ...]]:
    value = evaluation.value
    compatible = ((target_type == "int" and _int_type(value))
                  or (target_type == "boolean" and _boolean_type(value)))
    if not compatible:
        return UnknownValue(target_type), evaluation.diagnostics + _diag(
            "assignment_type_mismatch", f"cannot assign supported value to {target_type} local", span)
    if isinstance(value, (IntConstant, BooleanConstant)):
        return value, evaluation.diagnostics
    return UnknownValue(target_type), evaluation.diagnostics


def _evaluate_compound(statement: Assignment, environment: ConstantEnvironment,
                       variable_types: tuple[tuple[VariableId, str], ...]) -> EvaluationResult:
    op = statement.operator[:-1]
    synthetic = Binary(op, statement.target, statement.value, statement.span)
    # Reuse the same typed operator semantics and preserve read-before-write:
    # the target is looked up in the incoming environment, before assignment.
    return evaluate_expression(synthetic, environment, variable_types=variable_types)


def _transfer(node: CFGNode, environment: ConstantEnvironment,
              method: MethodIR,
              variable_types: tuple[tuple[VariableId, str], ...]) -> ConstantEnvironment:
    if not environment.reachable or node.kind in {NodeKind.ENTRY, NodeKind.EXIT}:
        return environment
    statement = node.statement
    if isinstance(statement, Declaration):
        values = dict(environment.values)
        variable = next(v for v in method.variables if v.id == statement.variable)
        if statement.initializer is None:
            values[statement.variable] = UninitializedValue(variable.type_name)
        else:
            evaluation = evaluate_expression(statement.initializer, environment,
                                             variable_types=variable_types)
            values[statement.variable] = _assigned_value(evaluation, variable.type_name,
                                                          statement.span)[0]
        return ConstantEnvironment(True, tuple(sorted(values.items(), key=lambda pair: pair[0].index)))
    if isinstance(statement, Assignment):
        values = dict(environment.values)
        variable = next(v for v in method.variables if v.id == statement.target.variable)
        if statement.operator == "=":
            evaluation = evaluate_expression(statement.value, environment,
                                             variable_types=variable_types)
        else:
            evaluation = _evaluate_compound(statement, environment, variable_types)
        values[statement.target.variable] = _assigned_value(evaluation, variable.type_name,
                                                             statement.span)[0]
        return ConstantEnvironment(True, tuple(sorted(values.items(), key=lambda pair: pair[0].index)))
    if isinstance(statement, Update):
        values = dict(environment.values)
        variable = next(v for v in method.variables if v.id == statement.target.variable)
        old = environment.value_for(statement.target.variable)
        if variable.type_name != "int":
            value: AbstractConstant = UnknownValue(variable.type_name)
        elif isinstance(old, IntConstant):
            delta = 1 if statement.operator == "++" else -1
            value = IntConstant(_wrap_int(old.value + delta))
        else:
            value = UnknownValue("int")
        values[statement.target.variable] = value
        return ConstantEnvironment(True, tuple(sorted(values.items(), key=lambda pair: pair[0].index)))
    # Conditions, returns, expression-only nodes, jumps and structural nodes
    # do not mutate local values in this side-effect-free IR subset.
    return environment


def _expression_tree_count(expression: Expression, depth: int, limit: int) -> int:
    if depth > limit:
        raise ResourceLimitError(f"constant expression depth exceeds max_expression_depth ({limit})")
    if isinstance(expression, Parenthesized):
        return 1 + _expression_tree_count(expression.expression, depth + 1, limit)
    if isinstance(expression, Unary):
        return 1 + _expression_tree_count(expression.operand, depth + 1, limit)
    if isinstance(expression, Binary):
        return (1 + _expression_tree_count(expression.left, depth + 1, limit)
                + _expression_tree_count(expression.right, depth + 1, limit))
    return 1


def _expression_observations(cfg: ControlFlowGraph,
                             solver: DataflowResult[ConstantEnvironment],
                             variable_types: tuple[tuple[VariableId, str], ...],
                             limits: ConstantPropagationLimits) -> tuple[ExpressionObservation, ...]:
    output: list[ExpressionObservation] = []
    active = set(solver.active_node_ids)

    def walk(node_id: int, expression: Expression, env: ConstantEnvironment,
             counter: list[int], depth: int = 0) -> None:
        if depth > limits.max_expression_depth:
            raise ResourceLimitError(f"constant expression depth exceeds max_expression_depth ({limits.max_expression_depth})")
        if len(output) >= limits.max_expression_observations_per_method:
            raise ResourceLimitError("constant expression observation limit exceeded "
                                     f"(max_expression_observations_per_method={limits.max_expression_observations_per_method})")
        output.append(ExpressionObservation(node_id, counter[0], expression,
                                           evaluate_expression(expression, env,
                                                              variable_types=variable_types)))
        counter[0] += 1
        if isinstance(expression, Parenthesized):
            walk(node_id, expression.expression, env, counter, depth + 1)
        elif isinstance(expression, Unary):
            special_min = (expression.operator == "-"
                           and isinstance(expression.operand, IntLiteral)
                           and expression.operand.spelling.replace("_", "") == "2147483648")
            if not special_min:
                walk(node_id, expression.operand, env, counter, depth + 1)
        elif isinstance(expression, Binary):
            walk(node_id, expression.left, env, counter, depth + 1)
            walk(node_id, expression.right, env, counter, depth + 1)

    for node in cfg.nodes:
        if node.id not in active or node.expression is None:
            continue
        walk(node.id, node.expression, solver.in_fact(node.id), [0])
    return tuple(output)


def _collect_diagnostics(method: MethodIR, cfg: ControlFlowGraph,
                         solver: DataflowResult[ConstantEnvironment],
                         observations: tuple[ExpressionObservation, ...],
                         variable_types: tuple[tuple[VariableId, str], ...]) -> tuple[Diagnostic, ...]:
    diagnostics: list[Diagnostic] = []
    for item in observations:
        diagnostics.extend(item.evaluation.diagnostics)
    # Assignments are type-checked conservatively without making this a full
    # Java type checker. Compound operators are re-evaluated at converged IN.
    for node_id in solver.active_node_ids:
        node = cfg.nodes[node_id]
        statement = node.statement
        if isinstance(statement, Declaration) and statement.initializer is not None:
            ev = evaluate_expression(statement.initializer, solver.in_fact(node_id),
                                     variable_types=variable_types)
            variable = next(v for v in method.variables if v.id == statement.variable)
            diagnostics.extend(_assigned_value(ev, variable.type_name, statement.span)[1])
        elif isinstance(statement, Assignment):
            variable = next(v for v in method.variables if v.id == statement.target.variable)
            ev = (evaluate_expression(statement.value, solver.in_fact(node_id), variable_types=variable_types)
                  if statement.operator == "=" else _evaluate_compound(statement, solver.in_fact(node_id), variable_types))
            diagnostics.extend(_assigned_value(ev, variable.type_name, statement.span)[1])
        elif isinstance(statement, Update):
            variable = next(v for v in method.variables if v.id == statement.target.variable)
            old = solver.in_fact(node_id).value_for(statement.target.variable)
            if variable.type_name != "int":
                diagnostics.append(Diagnostic(
                    "invalid_update_type", "increment and decrement require an int local", statement.span))
            elif isinstance(old, UninitializedValue):
                diagnostics.append(Diagnostic(
                    "uninitialized_value", "variable may be updated before an initialized value is available",
                    statement.target.span))
    unique: dict[tuple[str, SourceSpan, str], Diagnostic] = {}
    for diagnostic in diagnostics:
        unique[(diagnostic.code, diagnostic.span, diagnostic.message)] = diagnostic
    return tuple(unique.values())


def analyze_constant_propagation(
    method_ir: MethodIR,
    cfg: ControlFlowGraph,
    *,
    limits: ConstantPropagationLimits | None = None,
) -> ConstantPropagationResult:
    """Compute path-insensitive forward constants and converged expression facts."""
    limits = limits or ConstantPropagationLimits()
    if method_ir.status != "analyzable" or method_ir.body is None:
        raise ValueError("constant propagation requires an eligible complete MethodIR")
    if method_ir.id != cfg.method_id:
        raise ValueError("MethodIR and CFG method identities do not match")
    validate_cfg(cfg, method=method_ir)
    variable_types = _variable_type_map(method_ir)
    if set(variable for variable, _ in variable_types) != set(cfg.variable_ids):
        raise ValueError("CFG and MethodIR VariableId tables do not match")
    count = sum(_expression_tree_count(node.expression, 0, limits.max_expression_depth)
                for node in cfg.nodes if node.expression is not None)
    if count > limits.max_expression_observations_per_method:
        raise ResourceLimitError("constant expression observation limit exceeded "
                                 f"(max_expression_observations_per_method={limits.max_expression_observations_per_method})")

    domain = ConstantDomain(variable_types)
    boundary = _entry_environment(method_ir)
    problem = DataflowProblem(
        AnalysisDirection.FORWARD, domain.abstract_domain(),
        lambda node, env: _transfer(node, env, method_ir, variable_types), boundary,
    )
    solver = solve_dataflow(cfg, problem, limits=limits.dataflow)
    observations = _expression_observations(cfg, solver, variable_types, limits)
    diagnostics = _collect_diagnostics(method_ir, cfg, solver, observations, variable_types)
    result = ConstantPropagationResult(
        method_ir.id, _cfg_signature(cfg), tuple(v.id for v in method_ir.variables),
        variable_types, solver, observations, diagnostics,
    )
    if not validate_constant_propagation_result(method_ir, cfg, result):
        raise ValueError("constant propagation result failed fixed-point validation")
    return result


def validate_constant_propagation_result(method_ir: MethodIR, cfg: ControlFlowGraph,
                                         result: ConstantPropagationResult) -> bool:
    """Validate identity, variable environment shape, observations, and equations."""
    try:
        validate_cfg(cfg, method=method_ir)
    except ValueError:
        return False
    variable_types = _variable_type_map(method_ir)
    if (method_ir.status != "analyzable" or method_ir.body is None
            or method_ir.id != cfg.method_id or result.method_id != method_ir.id
            or result.cfg_signature != _cfg_signature(cfg)
            or result.variable_universe != tuple(v.id for v in method_ir.variables)
            or result.variable_types != variable_types):
        return False
    domain = ConstantDomain(variable_types)
    problem = DataflowProblem(
        AnalysisDirection.FORWARD, domain.abstract_domain(),
        lambda node, env: _transfer(node, env, method_ir, variable_types),
        _entry_environment(method_ir),
    )
    try:
        if not validate_dataflow_result(cfg, problem, result.solver_result):
            return False
    except (KeyError, TypeError, ValueError):
        return False
    expected_ids = tuple(v.id for v in method_ir.variables)
    expected_types = dict(variable_types)
    for node_id in result.solver_result.active_node_ids:
        for slot in (result.in_facts[node_id], result.out_facts[node_id]):
            env = slot.value
            if not slot.available or not isinstance(env, ConstantEnvironment) or not env.reachable:
                return False
            if tuple(ident for ident, _ in env.values) != expected_ids:
                return False
            for ident, value in env.values:
                if _abstract_type(value) != expected_types[ident]:
                    return False
    try:
        expected_observations = _expression_observations(
            cfg, result.solver_result, variable_types, ConstantPropagationLimits(
                max_expression_observations_per_method=max(1, len(result.expression_observations) + 1)))
        expected_diagnostics = _collect_diagnostics(method_ir, cfg, result.solver_result,
                                                   expected_observations, variable_types)
    except (ValueError, ResourceLimitError):
        return False
    return (result.expression_observations == expected_observations
            and result.diagnostics == expected_diagnostics)
