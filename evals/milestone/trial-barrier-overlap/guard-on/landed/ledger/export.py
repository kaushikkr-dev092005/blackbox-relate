"""CSV export of an invoice for the invoice-lite trial target."""


def format_cents(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    whole, frac = divmod(abs(cents), 100)
    return f"{sign}{whole}.{frac:02d}"


def csv_row(sku: str, qty: int, total_cents: int) -> str:
    return f"{sku},{qty},{format_cents(total_cents)}"


def export_csv(invoice) -> str:
    rows = ["sku,qty,total"]
    rows += [csv_row(sku, qty, qty * unit) for sku, qty, unit in invoice.lines]
    return "\n".join(rows) + "\n"
