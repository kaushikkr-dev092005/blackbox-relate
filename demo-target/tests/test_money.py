from decimal import Decimal

from ledger import money


def test_to_decimal_avoids_float_noise():
    assert money.to_decimal(0.1) == Decimal("0.1")


def test_round_half_up_rounds_half_cent_up():
    assert money.round_half_up(Decimal("0.125")) == Decimal("0.13")


def test_add_all_sums_cents():
    assert money.add_all(["1.10", "2.20", "3.30"]) == Decimal("6.60")


def test_split_evenly_gives_extra_cents_to_first_shares():
    assert money.split_evenly(Decimal("10.00"), 3) == [Decimal("3.34"), Decimal("3.33"), Decimal("3.33")]