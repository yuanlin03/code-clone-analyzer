"""Immutable, source-mapped intermediate representation for scalar Java methods."""

from dataclasses import dataclass
from typing import TypeAlias


@dataclass(frozen=True, slots=True, order=True)
class SourceSpan:
    """Half-open UTF-8 byte span and Tree-sitter-compatible source points."""

    start_byte: int
    end_byte: int
    start_line: int
    end_line: int
    start_column: int
    end_column: int


@dataclass(frozen=True, slots=True, order=True)
class VariableId:
    """Method-local identity, independent of Java identifier spelling."""

    index: int


@dataclass(frozen=True, slots=True)
class Variable:
    id: VariableId
    name: str
    type_name: str
    kind: str  # parameter or local
    span: SourceSpan


@dataclass(frozen=True, slots=True, order=True)
class MethodId:
    """Stable within one source: declaration order plus signature spelling."""

    index: int
    signature: str


@dataclass(frozen=True, slots=True)
class Diagnostic:
    code: str
    message: str
    span: SourceSpan


@dataclass(frozen=True, slots=True)
class IntLiteral:
    spelling: str
    span: SourceSpan


@dataclass(frozen=True, slots=True)
class BooleanLiteral:
    value: bool
    spelling: str
    span: SourceSpan


@dataclass(frozen=True, slots=True)
class VariableRef:
    variable: VariableId
    spelling: str
    span: SourceSpan


@dataclass(frozen=True, slots=True)
class Parenthesized:
    expression: "Expression"
    span: SourceSpan


@dataclass(frozen=True, slots=True)
class Unary:
    operator: str
    operand: "Expression"
    span: SourceSpan


@dataclass(frozen=True, slots=True)
class Binary:
    operator: str
    left: "Expression"
    right: "Expression"
    span: SourceSpan


Expression: TypeAlias = IntLiteral | BooleanLiteral | VariableRef | Parenthesized | Unary | Binary


@dataclass(frozen=True, slots=True)
class ReadOccurrence:
    variable: VariableId
    span: SourceSpan


@dataclass(frozen=True, slots=True)
class WriteOccurrence:
    variable: VariableId
    span: SourceSpan


@dataclass(frozen=True, slots=True)
class Effects:
    reads: tuple[ReadOccurrence, ...] = ()
    writes: tuple[WriteOccurrence, ...] = ()


@dataclass(frozen=True, slots=True)
class Block:
    statements: tuple["Statement", ...]
    span: SourceSpan
    effects: Effects


@dataclass(frozen=True, slots=True)
class Declaration:
    variable: VariableId
    initializer: Expression | None
    span: SourceSpan
    effects: Effects


@dataclass(frozen=True, slots=True)
class Assignment:
    target: VariableRef
    operator: str
    value: Expression
    span: SourceSpan
    effects: Effects


@dataclass(frozen=True, slots=True)
class Update:
    target: VariableRef
    operator: str
    prefix: bool
    span: SourceSpan
    effects: Effects


@dataclass(frozen=True, slots=True)
class If:
    condition: Expression
    consequence: "Statement"
    alternative: "Statement | None"
    span: SourceSpan
    effects: Effects


@dataclass(frozen=True, slots=True)
class While:
    condition: Expression
    body: "Statement"
    span: SourceSpan
    effects: Effects


@dataclass(frozen=True, slots=True)
class For:
    initializers: tuple["Statement", ...]
    condition: Expression | None
    updates: tuple["Statement", ...]
    body: "Statement"
    span: SourceSpan
    effects: Effects


@dataclass(frozen=True, slots=True)
class Return:
    value: Expression | None
    span: SourceSpan
    effects: Effects


@dataclass(frozen=True, slots=True)
class Break:
    span: SourceSpan
    effects: Effects = Effects()


@dataclass(frozen=True, slots=True)
class Continue:
    span: SourceSpan
    effects: Effects = Effects()


@dataclass(frozen=True, slots=True)
class Empty:
    span: SourceSpan
    effects: Effects = Effects()


@dataclass(frozen=True, slots=True)
class ExpressionStatement:
    expression: Expression
    span: SourceSpan
    effects: Effects


Statement: TypeAlias = Block | Declaration | Assignment | Update | If | While | For | Return | Break | Continue | Empty | ExpressionStatement


@dataclass(frozen=True, slots=True)
class MethodIR:
    id: MethodId
    name: str
    enclosing_class: str | None
    return_type: str
    parameters: tuple[VariableId, ...]
    variables: tuple[Variable, ...]
    body: Block | None
    span: SourceSpan
    status: str  # analyzable or unsupported
    diagnostics: tuple[Diagnostic, ...]
    # Retain the concrete body range even when scalar IR construction fails;
    # token-only matching can still use it without retaining a mutable CST.
    body_span: SourceSpan | None = None
    is_constructor: bool = False
