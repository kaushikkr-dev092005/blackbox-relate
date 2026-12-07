"""Discounts."""
from decimal import Decimal

from ledger import money


def percent_off(amount, pct):
    """Discount for `pct` percent of `amount`. Customer-facing, so halves round up."""
    return money.round_half_up(money.to_decimal(amount) * money.to_decimal(pct) / Decimal(100))


def bulk_discount_pct(qty):
    if qty >= 100:
        return 10
    if qty >= 50:
        return 5
    return 0


def apply_discount(amount, pct):
    return money.to_decimal(amount) - percent_off(amount, pct)
