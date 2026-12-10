from ledger.invoice import Invoice


def test_total_cents():
    assert Invoice([("A1", 2, 500), ("B2", 1, 250)]).total_cents() == 1250


def test_receipt_small_invoice():
    r = Invoice([("A1", 2, 500)]).receipt()
    assert r.splitlines()[-1] == "Total: 10.00"
