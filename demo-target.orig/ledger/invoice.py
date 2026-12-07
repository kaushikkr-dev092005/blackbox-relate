"""Invoices."""
from ledger import discounts, money, tax


class Invoice:
    def __init__(self, number, customer, region):
        self.number = number
        self.customer = customer
        self.region = region
        self.lines = []

    def add_line(self, item):
        self.lines.append(item)

    def quantity(self):
        return sum(item.qty for item in self.lines)

    def subtotal(self):
        return money.add_all([item.amount() for item in self.lines])

    def discount_total(self):
        pct = discounts.bulk_discount_pct(self.quantity())
        return discounts.percent_off(self.subtotal(), pct)

    def net(self):
        return self.subtotal() - self.discount_total()

    def tax_due(self):
        return tax.tax_for_region(self.net(), self.region)

    def total(self):
        return money.add_all([self.net(), self.tax_due()])
