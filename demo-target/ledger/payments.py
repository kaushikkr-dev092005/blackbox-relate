"""Payments."""
from ledger import money


def apply_payment(total, paid):
    return money.add_all([total, -money.to_decimal(paid)])


def is_settled(total, paid):
    return apply_payment(total, paid) <= 0


def installments(total, count):
    return money.split_evenly(total, count)
