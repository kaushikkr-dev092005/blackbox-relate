"""Reports over many invoices."""
from ledger import formatting, money


def revenue_summary(invoices):
    return {
        "count": len(invoices),
        "subtotal": money.add_all([inv.subtotal() for inv in invoices]),
        "tax": money.add_all([inv.tax_due() for inv in invoices]),
        "total": money.add_all([inv.total() for inv in invoices]),
    }


def top_invoice(invoices):
    return max(invoices, key=lambda inv: inv.total())


def render_report(invoices):
    summary = revenue_summary(invoices)
    lines = ["Invoices: %d" % summary["count"]]
    lines.append("Subtotal: " + formatting.format_money(summary["subtotal"]))
    lines.append("Tax: " + formatting.format_money(summary["tax"]))
    lines.append("Total: " + formatting.format_money(summary["total"]))
    return "\n".join(lines)
