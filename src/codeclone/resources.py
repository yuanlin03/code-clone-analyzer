"""Shared resource-limit settings and failures for bounded analysis layers."""

from dataclasses import dataclass


class ResourceLimitError(ValueError):
    """Raised when an explicitly configured analysis resource limit is exceeded."""


@dataclass(frozen=True, slots=True)
class ResourceLimits:
    """Engineering safeguards; defaults are conservative, not benchmark-tuned."""

    max_source_bytes: int = 1_048_576
    max_tokens: int = 5_000
    max_batch_files: int = 50
    max_dp_cells: int = 4_000_000
    max_matches: int = 10_000

    def __post_init__(self):
        for name in ("max_source_bytes", "max_tokens", "max_batch_files", "max_dp_cells", "max_matches"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                raise ValueError(f"{name} must be a positive integer")
