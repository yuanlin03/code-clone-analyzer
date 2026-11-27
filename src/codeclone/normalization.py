"""Configurable lexical token normalization.

Identifier normalization is lexical and does not resolve scopes or symbols.
"""

from dataclasses import dataclass
from enum import Enum
from .models import Token


class IdentifierMode(str, Enum):
    RAW = "raw"
    GENERIC = "generic"
    CONSISTENT = "consistent"


@dataclass(frozen=True, slots=True)
class NormalizationConfig:
    """Normalization policy. Literal categories use reserved ``<...>`` forms."""
    identifier_mode: IdentifierMode = IdentifierMode.RAW
    normalize_literals: bool = False


_LITERAL_CATEGORY = {
    "decimal_integer_literal": "<INTEGER>", "hex_integer_literal": "<INTEGER>",
    "octal_integer_literal": "<INTEGER>", "binary_integer_literal": "<INTEGER>",
    "decimal_floating_point_literal": "<FLOAT>", "hex_floating_point_literal": "<FLOAT>",
    "string_literal": "<STRING>", "character_literal": "<CHARACTER>",
}


def normalize_tokens(tokens: list[Token], config: NormalizationConfig) -> list[str]:
    """Return one normalized string per token; CONSISTENT mappings reset per call."""
    mode = IdentifierMode(config.identifier_mode)
    names: dict[str, str] = {}
    result = []
    for token in tokens:
        if config.normalize_literals and token.kind in _LITERAL_CATEGORY:
            result.append(_LITERAL_CATEGORY[token.kind])
        elif token.kind in {"identifier", "type_identifier"}:
            if mode is IdentifierMode.RAW:
                result.append(token.text)
            elif mode is IdentifierMode.GENERIC:
                result.append("<ID>")
            else:
                if token.text not in names:
                    names[token.text] = f"<ID_{len(names)}>"
                result.append(names[token.text])
        else:
            result.append(token.text)
    return result
