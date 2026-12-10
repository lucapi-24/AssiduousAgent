"""Monetary helpers. All amounts are ``Decimal``; floats are rejected to avoid rounding drift."""

from decimal import Decimal

# Maximum absolute difference accepted when checking that statements tie (one currency unit).
TOLERANCE = Decimal("1")


def to_decimal(value: Decimal | int | str) -> Decimal:
    """Convert a value to ``Decimal``. Floats are not accepted on purpose."""
    if isinstance(value, float):  # pragma: no cover - guarded by typing, kept for runtime safety
        msg = "Use Decimal, int or str for money, never float"
        raise TypeError(msg)
    return value if isinstance(value, Decimal) else Decimal(value)
