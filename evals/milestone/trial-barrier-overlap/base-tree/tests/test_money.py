from ledger import money


def test_to_cents():
    assert money.to_cents("12.50") == 1250


def test_fmt_small_amounts():
    assert money.fmt(1250) == "12.50"
    assert money.fmt(5) == "0.05"
    assert money.fmt(-1250) == "-12.50"
