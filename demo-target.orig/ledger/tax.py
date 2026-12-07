"""Sales tax."""
from decimal import Decimal

from ledger import money, validation

RATES = {
    "CA": Decimal("0.0725"),
    "NY": Decimal("0.04"),
    "TX": Decimal("0.0625"),
    "OR": Decimal("0"),
}


def tax_rate_for(region):
    validation.require_region(region, RATES)
    return RATES[region]


def tax_amount(net, rate):
    """Tax due on a net amount. The tax authority requires half-even rounding."""
    return money.round_money(money.to_decimal(net) * money.to_decimal(rate))


def tax_for_region(net, region):
    return tax_amount(net, tax_rate_for(region))


def gross(net, region):
    return money.add_all([net, tax_for_region(net, region)])
