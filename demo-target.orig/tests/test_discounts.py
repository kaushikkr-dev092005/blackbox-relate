from decimal import Decimal

from ledger import discounts


def test_percent_off_basic():
    assert discounts.percent_off(Decimal("200.00"), 10) == Decimal("20.00")


def test_percent_off_rounds_half_up():
    # 12.50 * 5% = 0.625 -> 0.63 for customers
    assert discounts.percent_off(Decimal("12.50"), 5) == Decimal("0.63")


def test_bulk_discount_tiers():
    assert [discounts.bulk_discount_pct(q) for q in (1, 50, 100)] == [0, 5, 10]


def test_apply_discount():
    assert discounts.apply_discount(Decimal("100.00"), 10) == Decimal("90.00")