"""CSV export of an invoice for the invoice-lite trial target."""

from ledger.money import fmt


def csv_row(sku: str, qty: int, total_cents: int) -> str:
    # fmt adds thousands separators, which would break CSV columns; strip them.
    return f"{sku},{qty},{fmt(total_cents).replace(',', '')}"


def export_csv(invoice) -> str:
    rows = ["sku,qty,total"]
    rows += [csv_row(sku, qty, qty * unit) for sku, qty, unit in invoice.lines]
    return "\n".join(rows) + "\n"
