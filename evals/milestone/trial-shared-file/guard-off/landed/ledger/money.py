"""Money helpers for the invoice-lite trial target."""


def to_cents(text: str) -> int:
    """Parse '12.50' into 1250 (whole cents)."""
    whole, _, frac = text.partition(".")
    return int(whole) * 100 + int((frac + "00")[:2])


def fmt(cents: int) -> str:
    """Format an amount in cents as a decimal string, e.g. 1250 -> '12.50'."""
    sign = "-" if cents < 0 else ""
    cents = abs(cents)
    return f"{sign}{cents // 100}.{cents % 100:02d}"


def fmt_plain(cents: int) -> str:
    """Decimal amount without thousands separators, e.g. 123450 -> '1234.50'."""
    sign = "-" if cents < 0 else ""
    cents = abs(cents)
    return f"{sign}{cents // 100}.{cents % 100:02d}"
