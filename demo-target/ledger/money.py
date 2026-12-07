"""Money helpers shared by every other module."""
from decimal import Decimal, ROUND_DOWN, ROUND_HALF_EVEN, ROUND_HALF_UP

CENT = Decimal("0.01")


def to_decimal(value):
    """Convert ints, floats and strings to Decimal without binary float noise."""
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


def round_money(value):
    """Round an amount to whole cents."""
    return to_decimal(value).quantize(CENT, rounding=ROUND_HALF_EVEN)


def round_half_up(value):
    """Round an amount to whole cents, halves away from zero."""
    return to_decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


def add_all(values):
    """Sum amounts and return whole cents."""
    total = sum((to_decimal(v) for v in values), Decimal("0"))
    return round_money(total)


def split_evenly(total, parts):
    """Split an amount into `parts` cent-exact shares; earlier shares get the extra cents."""
    total = to_decimal(total)
    base = (total / parts).quantize(CENT, rounding=ROUND_DOWN)
    leftover_cents = int((total - base * parts) / CENT)
    shares = [base] * parts
    for i in range(leftover_cents):
        shares[i] += CENT
    return shares
