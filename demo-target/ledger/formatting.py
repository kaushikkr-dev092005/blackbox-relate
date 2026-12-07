"""Text formatting."""


def format_money(amount, symbol="$"):
    return "%s%s" % (symbol, format(amount, ",.2f"))


def pad_right(text, width):
    return text.ljust(width)
