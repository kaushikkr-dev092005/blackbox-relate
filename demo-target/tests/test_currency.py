from decimal import Decimal

from ledger import currency


def test_rate_between():
    assert currency.rate_between("USD", "GBP") == Decimal("0.8")


def test_convert_rounds_half_even():
    # 1.25 * 0.5 = 0.625 -> 0.62 under ISO 4217 half-even conversion
    assert currency.convert(Decimal("1.25"), Decimal("0.5")) == Decimal("0.62")