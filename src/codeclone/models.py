"""Core immutable data models."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Token:
    """A lexical token with a half-open UTF-8 byte range.

    Lines are one-based. Columns are zero-based UTF-8 byte offsets. The end
    position is exclusive, matching ``end_byte``; a token ending at a newline
    therefore ends on the preceding line, just after its final byte.
    """

    kind: str
    text: str
    start_byte: int
    end_byte: int
    start_line: int
    end_line: int
    start_column: int
    end_column: int
