from decimal import Decimal

import pytest

from ledger import tax


def test_tax_rate_for_known_region():
    assert tax.tax_rate_for("TX") == Decimal("0.0625")


def test_tax_rate_for_unknown_region_raises():
    with pytest.raises(ValueError):
        tax.tax_rate_for("ZZ")


def test_tax_amount_simple():
    assert tax.tax_amount(Decimal("10.00"), Decimal("0.05")) == Decimal("0.50")


def test_tax_rounds_half_even_on_exact_half_cent():
    # 2.50 * 0.05 = 0.125: the tax authority rounds exact halves to the even cent.
    assert tax.tax_amount(Decimal("2.50"), Decimal("0.05")) == Decimal("0.12")


def test_tax_for_region_ca_rounds_half_even():
    # 10.00 * 0.0725 = 0.725 -> 0.72
    assert tax.tax_for_region(Decimal("10.00"), "CA") == Decimal("0.72")


def test_gross_adds_tax():
    assert tax.gross(Decimal("100.00"), "TX") == Decimal("106.25")