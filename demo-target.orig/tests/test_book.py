from decimal import Decimal

from ledger.book import Book


def test_balance_sums_account_entries():
    book = Book()
    book.post("cash", "10.00")
    book.post("cash", "5.25")
    book.post("fees", "1.00")
    assert book.balance("cash") == Decimal("15.25")


def test_balance_of_unknown_account_is_zero():
    assert Book().balance("nope") == Decimal("0.00")