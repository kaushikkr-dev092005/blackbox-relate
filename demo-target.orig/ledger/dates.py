"""Due dates."""
from datetime import timedelta


def due_date(issued, terms_days):
    return issued + timedelta(days=terms_days)


def is_overdue(due, today):
    return today > due
