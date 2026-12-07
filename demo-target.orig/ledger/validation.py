"""Input checks."""


def require_positive(value):
    if value <= 0:
        raise ValueError("value must be positive, got %r" % (value,))
    return value


def require_region(region, allowed):
    if region not in allowed:
        raise ValueError("unknown region %r" % (region,))
    return region
