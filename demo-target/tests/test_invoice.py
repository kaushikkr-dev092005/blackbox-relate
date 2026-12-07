from decimal import Decimal

from ledger.invoice import Invoice
from ledger.lineitem import LineItem


def make(region="OR"):
    return Invoice("INV-1", "acme", region)


def test_subtotal_adds_lines():
    inv = make()
    inv.add_line(LineItem("A", "a", 2, "10.00"))
    inv.add_line(LineItem("B", "b", 1, "5.50"))
    assert inv.subtotal() == Decimal("25.50")


def test_subtotal_with_half_cent_line_rounds_up():
    inv = make()
    inv.add_line(LineItem("A", "a", 1, "0.125"))
    inv.add_line(LineItem("B", "b", 1, "1.00"))
    assert inv.subtotal() == Decimal("1.13")


def test_tax_due_in_texas():
    inv = make("TX")
    inv.add_line(LineItem("A", "a", 1, "100.00"))
    assert inv.tax_due() == Decimal("6.25")


def test_bulk_discount_applied_to_total():
    inv = make("OR")
    inv.add_line(LineItem("A", "a", 100, "1.00"))
    assert inv.total() == Decimal("90.00")


def test_empty_invoice_total_is_zero():
    assert make().total() == Decimal("0.00")