"""Invoices for the invoice-lite trial target."""
from ledger import money


class Invoice:
    def __init__(self, lines):
        self.lines = list(lines)          # (sku, qty, unit_cents)

    def total_cents(self) -> int:
        return sum(qty * unit for _, qty, unit in self.lines)

    def receipt(self) -> str:
        rows = [f"{sku} x{qty} @ {money.fmt(unit)}" for sku, qty, unit in self.lines]
        rows.append(f"Total: {money.fmt(self.total_cents())}")
        return "\n".join(rows)
