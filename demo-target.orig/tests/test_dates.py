from datetime import date

from ledger import dates


def test_due_date_adds_terms():
    assert dates.due_date(date(2026, 1, 30), 30) == date(2026, 3, 1)


def test_is_overdue():
    assert dates.is_overdue(date(2026, 1, 1), date(2026, 1, 2))