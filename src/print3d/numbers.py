"""Shared numeric validation for public entry points.

``bool`` is deliberately not a number here: accepting it turns ``True`` into
``1.0`` and hides a caller mistake.  NaN and infinities are rejected before a
job or file is created, because comparisons such as ``value <= 0`` are false
for NaN and would let it through.
"""

from __future__ import annotations

import math
from typing import Any


def is_finite_number(value: Any) -> bool:
    """Return True only for a finite ``int``/``float`` that is not a bool."""

    return (
        not isinstance(value, bool)
        and isinstance(value, (int, float))
        and math.isfinite(float(value))
    )


def finite_float(value: Any, *, name: str) -> float:
    """Return ``value`` as a finite float, or raise ``ValueError``."""

    if not is_finite_number(value):
        raise ValueError(f"{name} must be a finite number")
    return float(value)


__all__ = ["finite_float", "is_finite_number"]
