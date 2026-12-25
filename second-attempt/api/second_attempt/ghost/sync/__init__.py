"""Synchronise two or more reps and explain where they first differ."""

from .compare import compare  # noqa: I001  (types first: compare depends on it)
from .types import GhostCompareError, RepSlice

__all__ = ["GhostCompareError", "RepSlice", "compare"]
