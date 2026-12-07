"""Currency conversion."""
from decimal import Decimal

from ledger import money

PER_USD = {"USD": Decimal("1"), "EUR": Decimal("0.5"), "GBP": Decimal("0.8")}


def rate_between(base, quote):
    return PER_USD[quote] / PER_USD[base]


def convert(amount, rate):
    """Convert an amount. ISO 4217 conversions round half-even."""
    return money.round_money(money.to_decimal(amount) * money.to_decimal(rate))
