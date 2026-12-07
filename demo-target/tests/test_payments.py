from decimal import Decimal

from ledger import payments


def test_apply_payment_leaves_balance():
    assert payments.apply_payment(Decimal("100.00"), Decimal("40.00")) == Decimal("60.00")


def test_installments_sum_to_total():
    parts = payments.installments(Decimal("100.00"), 3)
    assert sum(parts) == Decimal("100.00")