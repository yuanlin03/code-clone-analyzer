"""Method extraction and conservative lexical binding over Tree-sitter Java CST."""

from dataclasses import dataclass
import re

from tree_sitter import Node, Tree

from .ir import (
    Assignment, Binary, Block, BooleanLiteral, Break, Continue, Declaration,
    Diagnostic, Effects, Empty, Expression, ExpressionStatement, For, If,
    IntLiteral, MethodIR, MethodId, Parenthesized, ReadOccurrence, Return,
    SourceSpan, Unary, Update, Variable, VariableId, VariableRef, While,
    WriteOccurrence,
)
from .resources import ResourceLimitError


@dataclass(frozen=True, slots=True)
class BindingLimits:
    max_methods: int = 500
    max_statement_units: int = 2_000
    max_traversal_depth: int = 256

    def __post_init__(self):
        for key in ("max_methods", "max_statement_units", "max_traversal_depth"):
            value = getattr(self, key)
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                raise ValueError(f"{key} must be a positive integer")


class _Unsupported(Exception):
    def __init__(self, node: Node, message: str, code: str = "unsupported_syntax"):
        self.node, self.message, self.code = node, message, code


def source_span(node: Node) -> SourceSpan:
    return SourceSpan(node.start_byte, node.end_byte,
                      node.start_point.row + 1, node.end_point.row + 1,
                      node.start_point.column, node.end_point.column)


def _text(node: Node, data: bytes) -> str:
    return data[node.start_byte:node.end_byte].decode("utf-8")


def _type_text(node: Node | None, data: bytes) -> str:
    return _text(node, data) if node is not None else "void"


def _class_name(method: Node, data: bytes) -> str | None:
    parent = method.parent
    while parent is not None:
        if parent.type in {"class_declaration", "interface_declaration", "enum_declaration", "record_declaration", "annotation_type_declaration"}:
            name = parent.child_by_field_name("name")
            return _text(name, data) if name else None
        # Do not attribute methods inside anonymous/local class bodies to an
        # outer named class; those bodies are outside this method extraction.
        if parent.type == "object_creation_expression":
            return None
        parent = parent.parent
    return None


def _method_nodes(root: Node, limit: int, depth_limit: int) -> list[Node]:
    result: list[Node] = []
    stack = [(root, 0)]
    while stack:
        node, depth = stack.pop()
        if depth > depth_limit:
            raise ResourceLimitError(f"method extraction traversal depth exceeds max_traversal_depth ({depth_limit})")
        if node.type in {"method_declaration", "constructor_declaration"}:
            result.append(node)
            if len(result) > limit:
                raise ResourceLimitError(f"method count exceeds max_methods ({limit})")
            # A method cannot contain another declaration in the supported
            # Java grammar; prune its body to avoid accidental lambda/class hits.
            continue
        # Do not inspect anonymous or local class bodies for nested methods.
        if node.type == "object_creation_expression":
            continue
        stack.extend((child, depth + 1) for child in reversed(node.named_children))
    result.sort(key=lambda n: (n.start_byte, n.end_byte))
    return result


def extract_methods(tree: Tree, source: str, *, limits: BindingLimits | None = None) -> tuple[MethodIR, ...]:
    """Extract ordinary method declarations from an existing CST without parsing."""
    limits = limits or BindingLimits()
    data = source.encode("utf-8")
    methods = _method_nodes(tree.root_node, limits.max_methods, limits.max_traversal_depth)
    output = []
    for index, node in enumerate(methods):
        name_node = node.child_by_field_name("name")
        params_node = node.child_by_field_name("parameters")
        body_node = node.child_by_field_name("body")
        constructor = node.type == "constructor_declaration"
        return_node = node.child_by_field_name("type")
        name = _text(name_node, data) if name_node else "<missing>"
        parameter_types = []
        if params_node:
            for param in params_node.named_children:
                if param.type in {"formal_parameter", "spread_parameter", "receiver_parameter"}:
                    parameter_types.append(_type_text(param.child_by_field_name("type"), data))
                else:
                    parameter_types.append(param.type)
        return_type = "<constructor>" if constructor else _type_text(return_node, data)
        signature = f"{name}({','.join(parameter_types)})->{return_type}"
        builder = _MethodBuilder(node, source, data, limits)
        body = None
        try:
            builder.bind_parameters(params_node)
        except _Unsupported as error:
            builder.diagnostics.append(Diagnostic(error.code, error.message, source_span(error.node)))
        if constructor:
            builder.diagnostics.append(Diagnostic("unsupported_constructor", "constructors are outside the scalar method subset", source_span(node)))
            body = None
        elif return_type not in {"int", "boolean", "void"}:
            builder.diagnostics.append(Diagnostic("unsupported_type", f"unsupported method return type: {return_type}", source_span(return_node or node)))
            body = None
        elif body_node is None:
            builder.diagnostics.append(Diagnostic("no_method_body", "method has no body", source_span(node)))
        else:
            try:
                body = builder.statement(body_node, depth=0)
                assert isinstance(body, Block)
            except _Unsupported as error:
                builder.diagnostics.append(Diagnostic(error.code, error.message, source_span(error.node)))
                body = None
            except ResourceLimitError as error:
                builder.diagnostics.append(Diagnostic("resource_limit", str(error), source_span(node)))
                body = None
        status = "analyzable" if not builder.diagnostics else "unsupported"
        output.append(MethodIR(MethodId(index, signature), name, _class_name(node, data),
                              return_type, tuple(builder.parameters),
                              tuple(builder.variables), body, source_span(node), status,
                              tuple(builder.diagnostics),
                              source_span(body_node) if body_node is not None else None,
                              constructor))
    return tuple(output)


_ARITHMETIC = {"+", "-", "*", "/", "%"}
_COMPARISON = {"<", "<=", ">", ">=", "==", "!="}
_BOOLEAN = {"&&", "||", "&", "|", "^"}
_UNARY = {"!", "+", "-"}
_COMPOUND = {"+=", "-=", "*=", "/=", "%="}
_PRIMITIVES = {"int", "boolean"}


class _MethodBuilder:
    def __init__(self, method: Node, source: str, data: bytes, limits: BindingLimits):
        self.method, self.source, self.data, self.limits = method, source, data, limits
        self.variables: list[Variable] = []
        self.parameters: list[VariableId] = []
        self.diagnostics: list[Diagnostic] = []
        self.scopes: list[dict[str, VariableId]] = [{}]
        self.active_names: dict[str, VariableId] = {}
        self.loop_depth = 0
        self.units = 0

    def _unit(self, node: Node):
        self.units += 1
        if self.units > self.limits.max_statement_units:
            raise ResourceLimitError(f"statement IR units exceed max_statement_units ({self.limits.max_statement_units})")

    def _declare(self, name_node: Node, type_name: str, kind: str) -> VariableId:
        name = _text(name_node, self.data)
        if type_name not in _PRIMITIVES:
            raise _Unsupported(name_node, f"unsupported variable type: {type_name}", "unsupported_type")
        if name in self.active_names:
            raise _Unsupported(name_node, f"overlapping local declaration {name!r} is not allowed", "duplicate_local")
        ident = VariableId(len(self.variables))
        self.variables.append(Variable(ident, name, type_name, kind, source_span(name_node)))
        self.scopes[-1][name] = ident
        self.active_names[name] = ident
        if kind == "parameter":
            self.parameters.append(ident)
        return ident

    def _push_scope(self):
        self.scopes.append({})

    def _pop_scope(self):
        for name in self.scopes[-1]:
            self.active_names.pop(name, None)
        self.scopes.pop()

    def _resolve(self, node: Node) -> VariableRef:
        name = _text(node, self.data)
        for scope in reversed(self.scopes):
            if name in scope:
                return VariableRef(scope[name], name, source_span(node))
        raise _Unsupported(node, f"unresolved local-variable reference {name!r}", "unresolved_variable")

    def bind_parameters(self, params: Node | None):
        if params is None:
            return
        for param in params.named_children:
            if param.type != "formal_parameter":
                raise _Unsupported(param, f"unsupported parameter form: {param.type}")
            typ, name = param.child_by_field_name("type"), param.child_by_field_name("name")
            if typ is None or name is None:
                raise _Unsupported(param, "malformed parameter")
            self._declare(name, _text(typ, self.data), "parameter")

    def expression(self, node: Node, depth: int = 0) -> Expression:
        if depth > self.limits.max_traversal_depth:
            raise ResourceLimitError(f"expression traversal depth exceeds max_traversal_depth ({self.limits.max_traversal_depth})")
        typ = node.type
        if typ == "parenthesized_expression":
            child = next(iter(node.named_children), None)
            if child is None:
                raise _Unsupported(node, "empty parenthesized expression")
            return Parenthesized(self.expression(child, depth + 1), source_span(node))
        if typ == "identifier":
            return self._resolve(node)
        if typ in {"decimal_integer_literal", "hex_integer_literal", "octal_integer_literal", "binary_integer_literal"}:
            spelling = _text(node, self.data)
            return IntLiteral(spelling, source_span(node))
        if typ in {"true", "false"}:
            spelling = _text(node, self.data)
            return BooleanLiteral(spelling == "true", spelling, source_span(node))
        if typ in {"unary_expression"}:
            operator_node = next((c for c in node.children if not c.is_named), None)
            operand_node = next(iter(node.named_children), None)
            operator = _text(operator_node, self.data) if operator_node else ""
            if operator not in _UNARY or operand_node is None:
                raise _Unsupported(node, f"unsupported unary expression {operator!r}")
            return Unary(operator, self.expression(operand_node, depth + 1), source_span(node))
        if typ == "binary_expression":
            left, right = node.child_by_field_name("left"), node.child_by_field_name("right")
            op = node.child_by_field_name("operator")
            operator = _text(op, self.data) if op else ""
            if operator not in _ARITHMETIC | _COMPARISON | _BOOLEAN:
                raise _Unsupported(node, f"unsupported binary operator {operator!r}")
            if left is None or right is None:
                raise _Unsupported(node, "malformed binary expression")
            return Binary(operator, self.expression(left, depth + 1), self.expression(right, depth + 1), source_span(node))
        raise _Unsupported(node, f"unsupported expression: {typ}", "unsupported_expression")

    def _reads(self, expr: Expression) -> tuple[ReadOccurrence, ...]:
        if isinstance(expr, VariableRef):
            return (ReadOccurrence(expr.variable, expr.span),)
        if isinstance(expr, (IntLiteral, BooleanLiteral)):
            return ()
        if isinstance(expr, Parenthesized):
            return self._reads(expr.expression)
        if isinstance(expr, Unary):
            return self._reads(expr.operand)
        if isinstance(expr, Binary):
            return self._reads(expr.left) + self._reads(expr.right)
        raise TypeError(type(expr))

    def _effects(self, *expressions: Expression, writes: tuple[WriteOccurrence, ...] = ()) -> Effects:
        return Effects(tuple(read for expr in expressions for read in self._reads(expr)), writes)

    def _declaration(self, node: Node) -> tuple[Declaration, ...]:
        typ = next((c for c in node.named_children if c.type.endswith("type") or c.type in {"integral_type", "boolean_type"}), None)
        if typ is None:
            raise _Unsupported(node, "unsupported declaration type", "unsupported_type")
        type_name = _text(typ, self.data)
        result = []
        for child in node.named_children:
            if child.type != "variable_declarator":
                continue
            name = child.child_by_field_name("name")
            value = child.child_by_field_name("value")
            if name is None:
                raise _Unsupported(child, "malformed variable declarator")
            variable = self._declare(name, type_name, "local")
            initializer = self.expression(value) if value is not None else None
            writes = (WriteOccurrence(variable, source_span(name)),) if initializer is not None else ()
            effects = self._effects(*(tuple([initializer]) if initializer is not None else ()), writes=writes)
            result.append(Declaration(variable, initializer, source_span(child), effects))
        return tuple(result)

    def _assignment(self, node: Node) -> Assignment:
        left, right = node.child_by_field_name("left"), node.child_by_field_name("right")
        opnode = node.child_by_field_name("operator")
        operator = _text(opnode, self.data) if opnode else ""
        if left is None or right is None or left.type != "identifier":
            raise _Unsupported(node, "only simple local-variable assignment targets are supported")
        if operator != "=" and operator not in _COMPOUND:
            raise _Unsupported(node, f"unsupported assignment operator {operator!r}")
        target = self._resolve(left)
        value = self.expression(right)
        reads = self._reads(value)
        if operator != "=":
            reads = (ReadOccurrence(target.variable, target.span),) + reads
        effects = Effects(reads, (WriteOccurrence(target.variable, target.span),))
        return Assignment(target, operator, value, source_span(node), effects)

    def _update(self, node: Node) -> Update:
        operand = next((c for c in node.named_children if c.type == "identifier"), None)
        operator_node = next((c for c in node.children if not c.is_named and _text(c, self.data) in {"++", "--"}), None)
        if operand is None or operator_node is None:
            raise _Unsupported(node, "only standalone local increment/decrement is supported")
        target = self._resolve(operand)
        operator = _text(operator_node, self.data)
        prefix = node.children[0] == operator_node
        effects = Effects((ReadOccurrence(target.variable, target.span),), (WriteOccurrence(target.variable, target.span),))
        return Update(target, operator, prefix, source_span(node), effects)

    def _expression_statement(self, node: Node):
        exprnode = next(iter(node.named_children), None)
        if exprnode is None:
            return Empty(source_span(node))
        self._unit(node)
        if exprnode.type == "assignment_expression":
            return self._assignment(exprnode)
        if exprnode.type == "update_expression":
            return self._update(exprnode)
        expr = self.expression(exprnode)
        return ExpressionStatement(expr, source_span(node), self._effects(expr))

    def statement(self, node: Node, depth: int) -> Block | object:
        if depth > self.limits.max_traversal_depth:
            raise ResourceLimitError(f"IR traversal depth exceeds max_traversal_depth ({self.limits.max_traversal_depth})")
        typ = node.type
        if typ == "block":
            self._unit(node)
            self._push_scope()
            try:
                statements = []
                for child in node.children:
                    if child.type == ";":
                        self._unit(child)
                        statements.append(Empty(source_span(child)))
                    elif child.is_named:
                        statements.extend(self._statement_list(child, depth + 1))
                effects = Effects(tuple(r for stmt in statements for r in stmt.effects.reads),
                                  tuple(w for stmt in statements for w in stmt.effects.writes))
                return Block(tuple(statements), source_span(node), effects)
            finally:
                self._pop_scope()
        if typ == "local_variable_declaration":
            self._unit(node)
            return self._declaration(node)
        if typ == "expression_statement":
            return (self._expression_statement(node),)
        if typ == "if_statement":
            self._unit(node)
            cond = node.child_by_field_name("condition")
            cons = node.child_by_field_name("consequence")
            alt = node.child_by_field_name("alternative")
            if cond is None or cons is None:
                raise _Unsupported(node, "malformed if statement")
            condition = self.expression(cond)
            consequence = self._one_statement(cons, depth + 1)
            alternative = self._one_statement(alt, depth + 1) if alt else None
            effects = self._effects(condition)
            return If(condition, consequence, alternative, source_span(node), self._combine(effects, consequence, alternative))
        if typ == "while_statement":
            self._unit(node)
            cond, body = node.child_by_field_name("condition"), node.child_by_field_name("body")
            if cond is None or body is None:
                raise _Unsupported(node, "malformed while statement")
            condition = self.expression(cond)
            self.loop_depth += 1
            try:
                body_ir = self._one_statement(body, depth + 1)
            finally:
                self.loop_depth -= 1
            return While(condition, body_ir, source_span(node), self._combine(self._effects(condition), body_ir))
        if typ == "for_statement":
            self._unit(node)
            self._push_scope()
            try:
                body = node.child_by_field_name("body")
                close_paren = next((c for c in reversed(node.children) if c.type == ")"), None)
                if body is None and close_paren is not None:
                    body = next((c for c in node.children if c.type == ";" and c.start_byte >= close_paren.end_byte), None)
                cond_node = node.child_by_field_name("condition")
                semicolons = []
                pending = [node]
                while pending:
                    current = pending.pop()
                    if current.type == ";" and close_paren is not None and current.start_byte < close_paren.start_byte:
                        semicolons.append(current)
                    pending.extend(current.children)
                semicolons.sort(key=lambda c: c.start_byte)
                if len(semicolons) != 2:
                    raise _Unsupported(node, "malformed basic for header")
                first_semicolon, second_semicolon = semicolons
                init_nodes, update_nodes = [], []
                for child in node.named_children:
                    if child == body:
                        continue
                    if child.start_byte < first_semicolon.start_byte:
                        init_nodes.append(child)
                    elif child.start_byte >= second_semicolon.end_byte:
                        update_nodes.append(child)
                    elif child == cond_node:
                        continue
                    else:
                        raise _Unsupported(child, f"unsupported for condition component: {child.type}")
                init_nodes = [part for component in init_nodes for part in self._for_components(component, declaration=True)]
                update_nodes = [part for component in update_nodes for part in self._for_components(component, declaration=False)]
                initializers = tuple(
                    stmt
                    for n in init_nodes
                    for stmt in (self._statement_list(n, depth + 1) if n.type == "local_variable_declaration"
                                 else (self._for_component(n),))
                )
                condition = self.expression(cond_node) if cond_node is not None else None
                updates = tuple(self._for_component(n) for n in update_nodes)
                if body is None:
                    raise _Unsupported(node, "malformed for statement")
                self.loop_depth += 1
                try:
                    body_ir = self._one_statement(body, depth + 1)
                finally:
                    self.loop_depth -= 1
                cond_effect = self._effects(condition) if condition is not None else Effects()
                return For(initializers, condition, updates, body_ir, source_span(node),
                           self._combine_many(tuple(s.effects for s in initializers) + (cond_effect,) + tuple(s.effects for s in updates) + (body_ir.effects,)))
            finally:
                self._pop_scope()
        if typ == "return_statement":
            self._unit(node)
            value_node = next(iter(node.named_children), None)
            value = self.expression(value_node) if value_node else None
            return Return(value, source_span(node), self._effects(*(tuple([value]) if value else ())))
        if typ == "break_statement":
            self._unit(node)
            if self.loop_depth == 0:
                raise _Unsupported(node, "unlabeled break outside a supported loop")
            if any(c.type == "identifier" for c in node.named_children):
                raise _Unsupported(node, "labeled break is unsupported")
            return Break(source_span(node))
        if typ == "continue_statement":
            self._unit(node)
            if self.loop_depth == 0:
                raise _Unsupported(node, "unlabeled continue outside a supported loop")
            if any(c.type == "identifier" for c in node.named_children):
                raise _Unsupported(node, "labeled continue is unsupported")
            return Continue(source_span(node))
        if typ in {"empty_statement", ";"}:
            self._unit(node)
            return Empty(source_span(node))
        raise _Unsupported(node, f"unsupported statement: {typ}", "unsupported_statement")

    def _statement_list(self, node: Node, depth: int) -> tuple:
        result = self.statement(node, depth)
        return result if isinstance(result, tuple) else (result,)

    def _one_statement(self, node: Node | None, depth: int):
        if node is None:
            raise _Unsupported(self.method, "missing nested statement")
        result = self.statement(node, depth)
        if isinstance(result, tuple):
            if len(result) == 1:
                return result[0]
            raise _Unsupported(node, "multiple statements where one was expected")
        return result

    def _for_component(self, node: Node):
        self._unit(node)
        if node.type == "assignment_expression":
            return self._assignment(node)
        if node.type == "update_expression":
            return self._update(node)
        raise _Unsupported(node, f"unsupported for update component: {node.type}")

    def _for_components(self, node: Node, *, declaration: bool) -> tuple[Node, ...]:
        if node.type == "expression_list":
            return tuple(node.named_children)
        if declaration and node.type == "local_variable_declaration":
            # Declarators are represented as separate IR statements, while
            # preserving their source order.
            return (node,)
        if node.type in {"assignment_expression", "update_expression"}:
            return (node,)
        raise _Unsupported(node, f"unsupported for component: {node.type}")

    def _combine(self, initial: Effects, *statements) -> Effects:
        reads, writes = list(initial.reads), list(initial.writes)
        for stmt in statements:
            if stmt is not None:
                reads.extend(stmt.effects.reads)
                writes.extend(stmt.effects.writes)
        return Effects(tuple(reads), tuple(writes))

    def _combine_many(self, values: tuple[Effects, ...]) -> Effects:
        return Effects(tuple(r for e in values for r in e.reads), tuple(w for e in values for w in e.writes))
