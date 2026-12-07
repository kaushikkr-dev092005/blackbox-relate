"""A minimal double-entry-ish ledger book."""
from ledger import money


class Book:
    def __init__(self):
        self.entries = []

    def post(self, account, amount):
        self.entries.append((account, money.to_decimal(amount)))

    def balance(self, account):
        return money.add_all([amount for name, amount in self.entries if name == account])
