"""CSV export of an invoice for the invoice-lite trial target."""

from ledger.money import fmt


def csv_amount(cents: int) -> str:
    # fmt may add thousands separators, which would break CSV columns.
    return fmt(cents).replace(",", "")


def csv_row(sku: str, qty: int, total_cents: int) -> str:
    return f"{sku},{qty},{csv_amount(total_cents)}"


def export_csv(invoice) -> str:
    rows = ["sku,qty,total"]
    rows += [csv_row(sku, qty, qty * unit) for sku, qty, unit in invoice.lines]
    return "\n".join(rows) + "\n"
