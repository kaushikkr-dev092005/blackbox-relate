from decimal import Decimal

from ledger import formatting


def test_format_money_groups_thousands():
    assert formatting.format_money(Decimal("1234.5")) == "$1,234.50"
