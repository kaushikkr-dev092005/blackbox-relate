"""CSV export of an invoice for the invoice-lite trial target."""


def csv_row(sku: str, qty: int, total_cents: int) -> str:
    return f"{sku},{qty},{total_cents}"


def export_csv(invoice) -> str:
    rows = ["sku,qty,total"]
    rows += [csv_row(sku, qty, qty * unit) for sku, qty, unit in invoice.lines]
    return "\n".join(rows) + "\n"
