from decimal import Decimal

from ledger import lineitem


def test_line_total_simple():
    assert lineitem.line_total(2, Decimal("10.00")) == Decimal("20.00")


def test_line_total_half_cent_rounds_up():
    assert lineitem.line_total(1, Decimal("0.125")) == Decimal("0.13")


def test_line_total_three_at_835_rounds_up():
    assert lineitem.line_total(3, Decimal("0.835")) == Decimal("2.51")


def test_lineitem_amount_method():
    item = lineitem.LineItem("A1", "widget", 4, "2.50")
    assert item.amount() == Decimal("10.00")


def test_discounted_line_total():
    assert lineitem.discounted_line_total(10, Decimal("10.00"), 10) == Decimal("90.00")