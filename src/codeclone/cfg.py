"""Deterministic statement-level normal-control-flow graphs for MethodIR."""

from dataclasses import dataclass, replace
from enum import Enum

from .ir import (
    Assignment, Binary, Block, BooleanLiteral, Break, Continue, Declaration,
    Diagnostic, Effects, Empty, Expression, ExpressionStatement, For,
    If, IntLiteral, MethodId, MethodIR, Parenthesized, ReadOccurrence, Return,
    SourceSpan, Statement, Unary, Update, VariableId, VariableRef, While,
)
from .resources import ResourceLimitError


class NodeKind(str, Enum):
    ENTRY = "entry"
    EXIT = "exit"
    DECLARATION = "initialized_declaration"
    UNINITIALIZED_DECLARATION = "uninitialized_declaration"
    ASSIGNMENT = "assignment"
    UPDATE = "update"
    CONDITION = "condition"
    LOOP_CONDITION = "loop_condition"
    RETURN = "return"
    BREAK = "break"
    CONTINUE = "continue"
    EMPTY = "empty"
    EXPRESSION = "expression"


class EdgeKind(str, Enum):
    NORMAL = "normal"
    TRUE = "true"
    FALSE = "false"
    BACK = "back"
    BREAK = "break"
    CONTINUE = "continue"
    RETURN = "return"


@dataclass(frozen=True, slots=True)
class CFGNode:
    id: int
    kind: NodeKind
    span: SourceSpan | None
    expression: Expression | None = None
    statement: Statement | None = None
    effects: Effects = Effects()


@dataclass(frozen=True, slots=True, order=True)
class CFGEdge:
    source: int
    target: int
    kind: EdgeKind


@dataclass(frozen=True, slots=True)
class CFGLimits:
    max_nodes: int = 2_000
    max_edges: int = 5_000
    max_depth: int = 256

    def __post_init__(self):
        for name in ("max_nodes", "max_edges", "max_depth"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                raise ValueError(f"{name} must be a positive integer")


@dataclass(frozen=True, slots=True)
class ControlFlowGraph:
    method_id: MethodId
    entry_id: int
    exit_id: int
    nodes: tuple[CFGNode, ...]
    edges: tuple[CFGEdge, ...]
    reachable_node_ids: tuple[int, ...]
    unreachable_node_ids: tuple[int, ...]
    variable_ids: tuple[VariableId, ...]

    @property
    def entry(self) -> CFGNode:
        return self.nodes[self.entry_id]

    @property
    def exit(self) -> CFGNode:
        return self.nodes[self.exit_id]

    @property
    def predecessors(self) -> tuple[tuple[int, ...], ...]:
        incoming = [[] for _ in self.nodes]
        for edge in self.edges:
            incoming[edge.target].append(edge.source)
        return tuple(tuple(sorted(set(values))) for values in incoming)

    @property
    def successors(self) -> tuple[tuple[int, ...], ...]:
        outgoing = [[] for _ in self.nodes]
        for edge in self.edges:
            outgoing[edge.source].append(edge.target)
        return tuple(tuple(sorted(set(values))) for values in outgoing)


class CFGConstructionError(ValueError):
    """A complete CFG cannot be built from this method IR."""

    def __init__(self, diagnostics: tuple[Diagnostic, ...]):
        self.diagnostics = diagnostics
        super().__init__("; ".join(f"{d.code}: {d.message}" for d in diagnostics))


@dataclass(frozen=True, slots=True)
class _Port:
    node: int
    kind: EdgeKind


@dataclass(frozen=True, slots=True)
class _Condition:
    entry: int
    true_ports: tuple[_Port, ...]
    false_ports: tuple[_Port, ...]


@dataclass(slots=True)
class _LoopContext:
    continue_target: int
    break_ports: list[_Port]


def _expression_reads(expression: Expression, depth: int = 0, limit: int = 256) -> tuple[ReadOccurrence, ...]:
    if depth > limit:
        raise ResourceLimitError(f"CFG expression traversal depth exceeds max_depth ({limit})")
    if isinstance(expression, VariableRef):
        return (ReadOccurrence(expression.variable, expression.span),)
    if isinstance(expression, (IntLiteral, BooleanLiteral)):
        return ()
    if isinstance(expression, Parenthesized):
        return _expression_reads(expression.expression, depth + 1, limit)
    if isinstance(expression, Unary):
        return _expression_reads(expression.operand, depth + 1, limit)
    if isinstance(expression, Binary):
        return (_expression_reads(expression.left, depth + 1, limit)
                + _expression_reads(expression.right, depth + 1, limit))
    raise TypeError(f"unknown expression IR: {type(expression).__name__}")


def _has_short_circuit(expression: Expression, depth: int = 0, limit: int = 256) -> bool:
    if depth > limit:
        raise ResourceLimitError(f"CFG expression traversal depth exceeds max_depth ({limit})")
    if isinstance(expression, Parenthesized):
        return _has_short_circuit(expression.expression, depth + 1, limit)
    if isinstance(expression, Unary):
        return _has_short_circuit(expression.operand, depth + 1, limit)
    if isinstance(expression, Binary):
        return (expression.operator in {"&&", "||"}
                or _has_short_circuit(expression.left, depth + 1, limit)
                or _has_short_circuit(expression.right, depth + 1, limit))
    return False


def _unwrap(expression: Expression) -> Expression:
    while isinstance(expression, Parenthesized):
        expression = expression.expression
    return expression


class _Builder:
    def __init__(self, method: MethodIR, limits: CFGLimits):
        self.method = method
        self.limits = limits
        self.nodes: list[CFGNode] = []
        self.edges: list[CFGEdge] = []
        self.edge_keys: set[tuple[int, int, EdgeKind]] = set()
        self.loop_stack: list[_LoopContext] = []
        self.variable_ids = {v.id for v in method.variables}
        self.entry_id = self._node(NodeKind.ENTRY, method.span)
        self._exit_placeholder = -1

    def _node(self, kind: NodeKind, span: SourceSpan | None, expression: Expression | None = None,
              statement: Statement | None = None, effects: Effects = Effects()) -> int:
        if len(self.nodes) >= self.limits.max_nodes:
            raise ResourceLimitError(f"CFG node limit exceeded (max_nodes={self.limits.max_nodes})")
        ident = len(self.nodes)
        self.nodes.append(CFGNode(ident, kind, span, expression, statement, effects))
        return ident

    def _edge(self, source: int, target: int, kind: EdgeKind):
        key = (source, target, kind)
        if key in self.edge_keys:
            return
        if len(self.edges) >= self.limits.max_edges:
            raise ResourceLimitError(f"CFG edge limit exceeded (max_edges={self.limits.max_edges})")
        self.edge_keys.add(key)
        self.edges.append(CFGEdge(source, target, kind))

    def _connect(self, ports: tuple[_Port, ...] | list[_Port], target: int):
        for port in ports:
            self._edge(port.node, target, port.kind)

    def _check_depth(self, depth: int):
        if depth > self.limits.max_depth:
            raise ResourceLimitError(f"CFG construction depth exceeds max_depth ({self.limits.max_depth})")

    def _condition(self, expression: Expression, depth: int, kind: NodeKind = NodeKind.CONDITION) -> _Condition:
        self._check_depth(depth)
        expression = _unwrap(expression)
        if isinstance(expression, Binary) and expression.operator in {"&&", "||"}:
            left = self._condition(expression.left, depth + 1, kind)
            right = self._condition(expression.right, depth + 1, kind)
            if expression.operator == "&&":
                self._connect(left.true_ports, right.entry)
                return _Condition(left.entry, right.true_ports, left.false_ports + right.false_ports)
            self._connect(left.false_ports, right.entry)
            return _Condition(left.entry, left.true_ports + right.true_ports, right.false_ports)
        if (isinstance(expression, Unary) and expression.operator == "!"
                and _has_short_circuit(expression.operand, limit=self.limits.max_depth)):
            inner = self._condition(expression.operand, depth + 1, kind)
            return _Condition(inner.entry, inner.false_ports, inner.true_ports)
        if _has_short_circuit(expression, limit=self.limits.max_depth):
            span = getattr(expression, "span", self.method.span)
            self._unsupported("short_circuit_condition_shape",
                              "short-circuit operator nested inside a non-boolean condition form is not CFG-lowered",
                              span)
        node = self._node(kind, expression.span, expression=expression,
                          effects=Effects(_expression_reads(expression, limit=self.limits.max_depth), ()))
        return _Condition(node, (_Port(node, EdgeKind.TRUE),), (_Port(node, EdgeKind.FALSE),))

    def _reject_value_short_circuit(self, statement: Statement, depth: int = 0):
        self._check_depth(depth)
        if isinstance(statement, Block):
            for child in statement.statements:
                self._reject_value_short_circuit(child, depth + 1)
        elif isinstance(statement, Declaration):
            if statement.initializer is not None and _has_short_circuit(statement.initializer, limit=self.limits.max_depth):
                self._unsupported("short_circuit_value", "short-circuit expression in a declaration value is not CFG-lowered", statement.span)
        elif isinstance(statement, Assignment):
            if _has_short_circuit(statement.value, limit=self.limits.max_depth):
                self._unsupported("short_circuit_value", "short-circuit expression in an assignment value is not CFG-lowered", statement.span)
        elif isinstance(statement, ExpressionStatement):
            if _has_short_circuit(statement.expression, limit=self.limits.max_depth):
                self._unsupported("short_circuit_value", "short-circuit expression statement is not CFG-lowered", statement.span)
        elif isinstance(statement, Return):
            if statement.value is not None and _has_short_circuit(statement.value, limit=self.limits.max_depth):
                self._unsupported("short_circuit_value", "short-circuit expression in a return value is not CFG-lowered", statement.span)
        elif isinstance(statement, If):
            self._reject_value_short_circuit(statement.consequence, depth + 1)
            if statement.alternative is not None:
                self._reject_value_short_circuit(statement.alternative, depth + 1)
        elif isinstance(statement, (While, For)):
            if isinstance(statement, While):
                self._reject_value_short_circuit(statement.body, depth + 1)
            else:
                for child in statement.initializers + statement.updates:
                    self._reject_value_short_circuit(child, depth + 1)
                self._reject_value_short_circuit(statement.body, depth + 1)

    def _unsupported(self, code: str, message: str, span: SourceSpan):
        raise CFGConstructionError((Diagnostic(code, message, span),))

    def _node_for_simple(self, statement: Statement) -> int:
        if isinstance(statement, Declaration):
            kind = NodeKind.DECLARATION if statement.initializer is not None else NodeKind.UNINITIALIZED_DECLARATION
            effects = statement.effects
            expression = statement.initializer
        elif isinstance(statement, Assignment):
            kind, effects, expression = NodeKind.ASSIGNMENT, statement.effects, statement.value
        elif isinstance(statement, Update):
            kind, effects, expression = NodeKind.UPDATE, statement.effects, None
        elif isinstance(statement, Return):
            kind, effects, expression = NodeKind.RETURN, statement.effects, statement.value
        elif isinstance(statement, Break):
            kind, effects, expression = NodeKind.BREAK, statement.effects, None
        elif isinstance(statement, Continue):
            kind, effects, expression = NodeKind.CONTINUE, statement.effects, None
        elif isinstance(statement, Empty):
            kind, effects, expression = NodeKind.EMPTY, statement.effects, None
        elif isinstance(statement, ExpressionStatement):
            kind, effects, expression = NodeKind.EXPRESSION, statement.effects, statement.expression
        else:
            raise TypeError(f"not a simple CFG statement: {type(statement).__name__}")
        for occurrence in effects.reads + effects.writes:
            if occurrence.variable not in self.variable_ids:
                self._unsupported("invalid_variable_id", "statement effect references a VariableId outside its method", occurrence.span)
        return self._node(kind, statement.span, expression, statement, effects)

    def _simple(self, statement: Statement, incoming: tuple[_Port, ...], depth: int) -> tuple[_Port, ...]:
        self._check_depth(depth)
        node = self._node_for_simple(statement)
        self._connect(incoming, node)
        if isinstance(statement, Return):
            self._edge(node, self._exit_placeholder, EdgeKind.RETURN)
            return ()
        if isinstance(statement, Break):
            if not self.loop_stack:
                self._unsupported("break_outside_loop", "break has no enclosing loop target", statement.span)
            self.loop_stack[-1].break_ports.append(_Port(node, EdgeKind.BREAK))
            return ()
        if isinstance(statement, Continue):
            if not self.loop_stack:
                self._unsupported("continue_outside_loop", "continue has no enclosing loop target", statement.span)
            self._edge(node, self.loop_stack[-1].continue_target, EdgeKind.CONTINUE)
            return ()
        return (_Port(node, EdgeKind.NORMAL),)

    def _statement(self, statement: Statement, incoming: tuple[_Port, ...], depth: int) -> tuple[_Port, ...]:
        self._check_depth(depth)
        if isinstance(statement, Block):
            if not statement.statements:
                node = self._node(NodeKind.EMPTY, statement.span, statement=statement, effects=statement.effects)
                self._connect(incoming, node)
                return (_Port(node, EdgeKind.NORMAL),)
            current = incoming
            for child in statement.statements:
                current = self._statement(child, current, depth + 1)
            return current
        if isinstance(statement, If):
            condition = self._condition(statement.condition, depth + 1)
            self._connect(incoming, condition.entry)
            then_out = self._statement(statement.consequence, condition.true_ports, depth + 1)
            else_out = (self._statement(statement.alternative, condition.false_ports, depth + 1)
                        if statement.alternative is not None else condition.false_ports)
            return then_out + else_out
        if isinstance(statement, While):
            condition = self._condition(statement.condition, depth + 1, NodeKind.LOOP_CONDITION)
            self._connect(incoming, condition.entry)
            context = _LoopContext(condition.entry, [])
            self.loop_stack.append(context)
            try:
                body_out = self._statement(statement.body, condition.true_ports, depth + 1)
            finally:
                self.loop_stack.pop()
            for port in body_out:
                self._edge(port.node, condition.entry, EdgeKind.BACK)
            return condition.false_ports + tuple(context.break_ports)
        if isinstance(statement, For):
            current = incoming
            for initializer in statement.initializers:
                current = self._statement(initializer, current, depth + 1)

            # Header components are emitted in source order (init, condition,
            # update), while their edges follow Java execution order.
            if statement.condition is None:
                loop_node = self._node(NodeKind.LOOP_CONDITION, statement.span, effects=Effects())
                condition = _Condition(loop_node, (_Port(loop_node, EdgeKind.TRUE),), ())
            else:
                condition = self._condition(statement.condition, depth + 1, NodeKind.LOOP_CONDITION)
            self._connect(current, condition.entry)

            update_entry = None
            update_out: tuple[_Port, ...] = ()
            if statement.updates:
                before = len(self.nodes)
                update_out = self._statement_sequence(statement.updates, (), depth + 1)
                if len(self.nodes) > before:
                    update_entry = before
            continue_target = update_entry if update_entry is not None else condition.entry
            context = _LoopContext(continue_target, [])
            self.loop_stack.append(context)
            try:
                body_out = self._statement(statement.body, condition.true_ports, depth + 1)
            finally:
                self.loop_stack.pop()
            if update_entry is not None:
                self._connect(body_out, update_entry)
                for port in update_out:
                    self._edge(port.node, condition.entry, EdgeKind.BACK)
            else:
                for port in body_out:
                    self._edge(port.node, condition.entry, EdgeKind.BACK)
            return condition.false_ports + tuple(context.break_ports)
        return self._simple(statement, incoming, depth)

    def _statement_sequence(self, statements: tuple[Statement, ...], incoming: tuple[_Port, ...], depth: int) -> tuple[_Port, ...]:
        current = incoming
        for statement in statements:
            current = self._statement(statement, current, depth + 1)
        return current

    def build(self) -> ControlFlowGraph:
        assert self.method.body is not None
        self._reject_value_short_circuit(self.method.body)
        open_ports = self._statement(self.method.body, (_Port(self.entry_id, EdgeKind.NORMAL),), 0)
        # Exit is allocated after source nodes so source-order node IDs remain
        # stable. Return edges use a private placeholder until this point.
        exit_id = self._node(NodeKind.EXIT, self.method.span)
        self.edges = [replace(edge, target=exit_id) if edge.target == self._exit_placeholder else edge for edge in self.edges]
        self.edge_keys = {(edge.source, edge.target, edge.kind) for edge in self.edges}
        self._connect(open_ports, exit_id)
        graph_without_reachability = ControlFlowGraph(self.method.id, self.entry_id, exit_id,
                                                      tuple(self.nodes), tuple(self.edges), (), (),
                                                      tuple(v.id for v in self.method.variables))
        reachable = _reachable(graph_without_reachability)
        unreachable = tuple(node.id for node in self.nodes if node.id not in reachable)
        graph = replace(graph_without_reachability,
                        reachable_node_ids=tuple(sorted(reachable)),
                        unreachable_node_ids=unreachable)
        validate_cfg(graph, method=self.method)
        return graph


def _reachable(graph: ControlFlowGraph) -> set[int]:
    successors = graph.successors
    seen = {graph.entry_id}
    work = [graph.entry_id]
    while work:
        node = work.pop()
        for successor in successors[node]:
            if successor not in seen:
                seen.add(successor)
                work.append(successor)
    return seen


def validate_cfg(graph: ControlFlowGraph, *, method: MethodIR | None = None) -> None:
    """Raise ValueError when a graph invariant is violated."""
    if len({node.id for node in graph.nodes}) != len(graph.nodes):
        raise ValueError("CFG node IDs must be unique")
    if [node.id for node in graph.nodes] != list(range(len(graph.nodes))):
        raise ValueError("CFG node IDs must be contiguous and ordered")
    if sum(node.kind is NodeKind.ENTRY for node in graph.nodes) != 1:
        raise ValueError("CFG must contain exactly one entry")
    if sum(node.kind is NodeKind.EXIT for node in graph.nodes) != 1:
        raise ValueError("CFG must contain exactly one exit")
    if not (0 <= graph.entry_id < len(graph.nodes) and 0 <= graph.exit_id < len(graph.nodes)):
        raise ValueError("entry/exit IDs must exist")
    if graph.entry.kind is not NodeKind.ENTRY or graph.exit.kind is not NodeKind.EXIT:
        raise ValueError("entry_id/exit_id do not identify sentinel nodes")
    keys = set()
    for edge in graph.edges:
        if edge.source not in range(len(graph.nodes)) or edge.target not in range(len(graph.nodes)):
            raise ValueError("CFG edge endpoint does not exist")
        key = edge.source, edge.target, edge.kind
        if key in keys:
            raise ValueError("duplicate CFG edge")
        keys.add(key)
    if graph.predecessors[graph.entry_id]:
        raise ValueError("entry node must have no incoming edges")
    if graph.successors[graph.exit_id]:
        raise ValueError("exit node must have no outgoing edges")
    variables = set(graph.variable_ids)
    method_span = method.span if method is not None else None
    for node in graph.nodes:
        if node.span is not None:
            span = node.span
            if span.start_byte < 0 or span.end_byte < span.start_byte or span.start_line < 1 or span.end_line < span.start_line or span.start_column < 0 or span.end_column < 0:
                raise ValueError("invalid source span")
            if method_span and not (method_span.start_byte <= span.start_byte <= span.end_byte <= method_span.end_byte):
                raise ValueError("CFG node span is outside its method span")
        for occurrence in node.effects.reads + node.effects.writes:
            if occurrence.variable not in variables:
                raise ValueError("CFG effect references an unknown VariableId")
    for node in graph.nodes:
        outgoing = [edge for edge in graph.edges if edge.source == node.id]
        if node.kind is NodeKind.RETURN and (len(outgoing) != 1 or outgoing[0].kind is not EdgeKind.RETURN or outgoing[0].target != graph.exit_id):
            raise ValueError("every return must target exit and have no normal successor")
        if node.kind is NodeKind.BREAK and (len(outgoing) != 1 or outgoing[0].kind is not EdgeKind.BREAK):
            raise ValueError("every break must have exactly one valid break edge")
        if node.kind is NodeKind.CONTINUE and (len(outgoing) != 1 or outgoing[0].kind is not EdgeKind.CONTINUE):
            raise ValueError("every continue must have exactly one valid continue edge")
        if node.kind is NodeKind.CONTINUE and graph.nodes[outgoing[0].target].kind not in {
            NodeKind.CONDITION, NodeKind.LOOP_CONDITION, NodeKind.UPDATE, NodeKind.ASSIGNMENT,
        }:
            raise ValueError("continue target must be a loop condition or update node")
    for edge in graph.edges:
        source_kind, target_kind = graph.nodes[edge.source].kind, graph.nodes[edge.target].kind
        if edge.kind in {EdgeKind.TRUE, EdgeKind.FALSE} and source_kind not in {NodeKind.CONDITION, NodeKind.LOOP_CONDITION}:
            raise ValueError("true/false edges must leave a condition node")
        if edge.kind is EdgeKind.BACK and target_kind not in {NodeKind.CONDITION, NodeKind.LOOP_CONDITION}:
            raise ValueError("back edges must target a loop condition")
    expected_reachable = tuple(sorted(_reachable(graph)))
    expected_unreachable = tuple(node.id for node in graph.nodes if node.id not in set(expected_reachable))
    if graph.reachable_node_ids != expected_reachable or graph.unreachable_node_ids != expected_unreachable:
        raise ValueError("reachability sets disagree with graph traversal")


def build_cfg(method_ir: MethodIR, *, limits: CFGLimits | None = None) -> ControlFlowGraph:
    """Build a complete CFG for an eligible method IR, or fail explicitly."""
    limits = limits or CFGLimits()
    if method_ir.status != "analyzable" or method_ir.body is None:
        diagnostics = method_ir.diagnostics or (Diagnostic("ineligible_method", "method IR is not eligible for CFG construction", method_ir.span),)
        raise CFGConstructionError(tuple(diagnostics))
    try:
        return _Builder(method_ir, limits).build()
    except ResourceLimitError:
        raise
