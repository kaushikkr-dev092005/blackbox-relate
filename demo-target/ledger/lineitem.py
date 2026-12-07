"""Invoice line items."""
from ledger import discounts, money, validation


class LineItem:
    def __init__(self, sku, description, qty, unit_price):
        validation.require_positive(qty)
        self.sku = sku
        self.description = description
        self.qty = qty
        self.unit_price = money.to_decimal(unit_price)

    def amount(self):
        return line_total(self.qty, self.unit_price)


def line_total(qty, unit_price):
    """Amount charged for `qty` units. Customer-facing, so halves round up."""
    return money.round_money(money.to_decimal(qty) * money.to_decimal(unit_price))


def discounted_line_total(qty, unit_price, pct):
    return discounts.apply_discount(line_total(qty, unit_price), pct)
