from ledger.customers import Customer, normalize_email


def test_normalize_email():
    assert normalize_email("  Ada@Example.COM ") == "ada@example.com"


def test_display_name():
    assert Customer(" Ada ", "ADA@example.com", "CA").display_name() == "Ada <ada@example.com>"