"""Customers."""


def normalize_email(email):
    return email.strip().lower()


class Customer:
    def __init__(self, name, email, region):
        self.name = name.strip()
        self.email = normalize_email(email)
        self.region = region

    def display_name(self):
        return "%s <%s>" % (self.name, self.email)
