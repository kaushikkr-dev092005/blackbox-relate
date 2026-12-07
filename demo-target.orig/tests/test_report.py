from decimal import Decimal

from ledger import report
from ledger.invoice import Invoice
from ledger.lineitem import LineItem


def invoice(number, price, qty=1):
    inv = Invoice(number, "acme", "OR")
    inv.add_line(LineItem("A", "a", qty, price))
    return inv


def test_revenue_summary_counts_invoices():
    summary = report.revenue_summary([invoice("1", "10.00"), invoice("2", "5.00")])
    assert summary["count"] == 2 and summary["total"] == Decimal("15.00")


def test_revenue_summary_subtotal_with_half_cent_invoice():
    summary = report.revenue_summary([invoice("1", "0.125"), invoice("2", "10.00")])
    assert summary["subtotal"] == Decimal("10.13")


def test_render_report_lists_totals():
    text = report.render_report([invoice("1", "1000.00")])
    assert "Total: $1,000.00" in text