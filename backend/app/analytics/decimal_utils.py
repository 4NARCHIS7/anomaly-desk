"""Pure Decimal math, robust statistics, and Russian formatting utilities (zero FLOAT)."""

from __future__ import annotations

from collections.abc import Sequence
from decimal import ROUND_HALF_UP, Decimal

ZERO = Decimal("0.00")
ONE = Decimal("1")
TWO = Decimal("2")
TWO_PLACES = Decimal("0.01")
THREE_PLACES = Decimal("0.001")
FOUR_PLACES = Decimal("0.0001")

NBSP = "\u00a0"
MINUS = "\u2212"


def q2(value: Decimal) -> Decimal:
    """Quantize monetary values to kopeks (2 decimal places, ROUND_HALF_UP)."""
    return value.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


def q3(value: Decimal) -> Decimal:
    """Quantize volume values to 3 decimal places (liters)."""
    return value.quantize(THREE_PLACES, rounding=ROUND_HALF_UP)


def q4(value: Decimal) -> Decimal:
    """Quantize ratios and rates to 4 decimal places."""
    return value.quantize(FOUR_PLACES, rounding=ROUND_HALF_UP)


def safe_div(numerator: Decimal, denominator: Decimal, default: Decimal = ZERO) -> Decimal:
    """Divide two Decimals safely without ZeroDivisionError."""
    if denominator == 0:
        return default
    return numerator / denominator


def decimal_median(values: Sequence[Decimal]) -> Decimal:
    """Compute exact median of a non-empty Decimal sequence."""
    if not values:
        raise ValueError("Cannot compute median of an empty sequence.")
    ordered = sorted(values)
    n = len(ordered)
    mid = n // 2
    if n % 2 == 1:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) / TWO


def decimal_percentile(sorted_values: Sequence[Decimal], p: Decimal) -> Decimal:
    """Compute exact linear-interpolated percentile p in [0, 1] on sorted Decimals."""
    if not sorted_values:
        raise ValueError("Cannot compute percentile of an empty sequence.")
    if p < Decimal("0") or p > Decimal("1"):
        raise ValueError(f"Percentile p must be in [0, 1], got {p}.")
    n = len(sorted_values)
    if n == 1:
        return sorted_values[0]
    pos = p * Decimal(n - 1)
    lo = int(pos)
    hi = min(lo + 1, n - 1)
    frac = pos - Decimal(lo)
    return sorted_values[lo] + (sorted_values[hi] - sorted_values[lo]) * frac


def decimal_iqr(values: Sequence[Decimal]) -> Decimal:
    """Compute interquartile range (Q3 - Q1) using exact Decimal interpolation."""
    if not values:
        raise ValueError("Cannot compute IQR of an empty sequence.")
    ordered = sorted(values)
    q1 = decimal_percentile(ordered, Decimal("0.25"))
    q3 = decimal_percentile(ordered, Decimal("0.75"))
    return q3 - q1


def decimal_mad(values: Sequence[Decimal]) -> tuple[Decimal, Decimal]:
    """Return (median, raw_mad) using pure Decimal arithmetic."""
    med = decimal_median(values)
    abs_devs = [abs(v - med) for v in values]
    return med, decimal_median(abs_devs)


def _format_grouped_decimal(val: Decimal, places: int, *, signed: bool = False) -> str:
    """Format a Decimal with NBSP thousands separators, Russian comma, and Unicode minus."""
    quant = Decimal("1") if places == 0 else Decimal("1").scaleb(-places)
    rounded = val.quantize(quant, rounding=ROUND_HALF_UP)
    if rounded == 0:
        rounded = Decimal("0").quantize(quant)

    sign = ""
    if rounded < 0:
        sign = MINUS
        rounded = -rounded
    elif signed and rounded > 0:
        sign = "+"

    raw_str = f"{rounded:.{places}f}"
    if "." in raw_str:
        int_part, frac_part = raw_str.split(".", 1)
    else:
        int_part, frac_part = raw_str, ""

    # Group thousands from right to left using non-breaking spaces
    groups: list[str] = []
    while len(int_part) > 3:
        groups.append(int_part[-3:])
        int_part = int_part[:-3]
    groups.append(int_part)
    grouped_int = NBSP.join(reversed(groups))

    if places > 0:
        return f"{sign}{grouped_int},{frac_part}"
    return f"{sign}{grouped_int}"


def format_ru(value: Decimal, unit: str, *, signed: bool = False) -> str:
    """Format a deterministic numeric fact for Russian executive UI and FactLedger."""
    if unit == "rub":
        return f"{_format_grouped_decimal(value, 2, signed=signed)}{NBSP}₽"
    if unit == "pct":
        return f"{_format_grouped_decimal(value * Decimal('100'), 1, signed=signed)}%"
    if unit == "pct_points":
        return f"{_format_grouped_decimal(value, 1, signed=signed)}%"
    if unit == "pp":
        return f"{_format_grouped_decimal(value * Decimal('100'), 1, signed=signed)}{NBSP}п.п."
    if unit == "liters":
        return f"{_format_grouped_decimal(value, 2, signed=signed)}{NBSP}л"
    if unit == "units":
        return f"{_format_grouped_decimal(value, 0, signed=signed)}{NBSP}шт."
    if unit == "days":
        return f"{_format_grouped_decimal(value, 0, signed=signed)}{NBSP}дн."
    if unit == "ratio":
        return f"{_format_grouped_decimal(value, 2, signed=signed)}×"
    return _format_grouped_decimal(value, 2, signed=signed)
