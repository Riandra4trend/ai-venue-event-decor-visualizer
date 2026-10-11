"""Exact money and quantity arithmetic for BOMs and quotes (ARCHITECTURE §5.4/§5.5).

Money is integer IDR. Every product/percentage is computed with :class:`~decimal.Decimal` and rounded
**half up** (``round_half_up``), never with binary floats (``0.15 × 10`` must give ``1.5``, not
``1.4999…``). Quantities are floats rounded to 2 decimals for storage; ceilings use Decimal too
(``300 × 1.05`` must give 315 chairs, not 316).
"""

from __future__ import annotations

import math
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

_ONE = Decimal(1)
_CENT = Decimal("0.01")


def to_decimal(value: Any) -> Decimal:
    """Exact decimal for ints, Decimals and floats (floats via their shortest repr: ``0.1`` → ``0.1``)."""
    if isinstance(value, Decimal):
        return value
    if isinstance(value, bool):
        return Decimal(int(value))
    if isinstance(value, int):
        return Decimal(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("non-finite number")
        return Decimal(repr(value))
    try:
        return Decimal(str(value).strip())
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"not a number: {value!r}") from exc


def round_half_up(value: Any) -> int:
    """Round to the nearest integer, halves away from zero (``2.5`` → 3, ``2.4999`` → 2)."""
    return int(to_decimal(value).quantize(_ONE, rounding=ROUND_HALF_UP))


def round2(value: Any) -> float:
    """Round half up to 2 decimals and return a float (storage format of quantities)."""
    return float(to_decimal(value).quantize(_CENT, rounding=ROUND_HALF_UP))


def ceil_int(value: Any) -> int:
    """Smallest integer ≥ *value* (exact decimal arithmetic)."""
    return int(to_decimal(value).quantize(_ONE, rounding=ROUND_CEILING))


def ceil_to_step(value: Any, step: Any = "0.5") -> Decimal:
    """Round *value* up to a multiple of *step* (``13.3`` → ``13.5`` for step 0.5)."""
    d = to_decimal(value)
    s = to_decimal(step)
    if s <= 0:
        raise ValueError("step must be positive")
    return (d / s).quantize(_ONE, rounding=ROUND_CEILING) * s


def line_total(quantity: Any, unit_price: int) -> int:
    """``round_half_up(quantity × unit_price)`` in integer IDR."""
    return round_half_up(to_decimal(quantity) * to_decimal(int(unit_price)))


def pct_of(amount: Any, pct: Any) -> int:
    """``round_half_up(amount × pct / 100)``."""
    return round_half_up(to_decimal(amount) * to_decimal(pct) / Decimal(100))


def bp_of(amount: Any, basis_points: int) -> int:
    """``round_half_up(amount × basis_points / 10000)`` (PPN 11 % = 1100 bp)."""
    return round_half_up(to_decimal(amount) * Decimal(int(basis_points)) / Decimal(10000))


# ---------------------------------------------------------------------------------------------
# formatting
# ---------------------------------------------------------------------------------------------
def _group(digits: str, sep: str) -> str:
    out = []
    while len(digits) > 3:
        out.append(digits[-3:])
        digits = digits[:-3]
    out.append(digits)
    return sep.join(reversed(out))


def format_idr(amount: Any) -> str:
    """``12500000`` → ``"Rp 12.500.000"`` (dot thousands separator, both languages)."""
    value = round_half_up(amount)
    sign = "-" if value < 0 else ""
    return f"{sign}Rp {_group(str(abs(value)), '.')}"


def format_number(value: Any, locale: str = "id", *, max_decimals: int = 2) -> str:
    """Localized number without trailing zeros: id ``1.260,5`` / en ``1,260.5``."""
    d = to_decimal(value).quantize(Decimal(1).scaleb(-max_decimals), rounding=ROUND_HALF_UP)
    sign = "-" if d < 0 else ""
    d = abs(d)
    text = format(d, "f")
    whole, _, frac = text.partition(".")
    frac = frac.rstrip("0")
    thousands, decimal_sep = (".", ",") if locale == "id" else (",", ".")
    out = _group(whole, thousands)
    if frac:
        out += decimal_sep + frac
    return sign + out


def format_pct(value: Any, locale: str = "id") -> str:
    """``11`` → ``"11%"``; ``12.5`` → ``"12,5%"`` (id) / ``"12.5%"`` (en)."""
    return f"{format_number(value, locale)}%"


def format_bp(basis_points: int, locale: str = "id") -> str:
    """``1100`` → ``"11%"``."""
    return format_pct(Decimal(int(basis_points)) / Decimal(100), locale)


__all__ = [
    "bp_of",
    "ceil_int",
    "ceil_to_step",
    "format_bp",
    "format_idr",
    "format_number",
    "format_pct",
    "line_total",
    "pct_of",
    "round2",
    "round_half_up",
    "to_decimal",
]
