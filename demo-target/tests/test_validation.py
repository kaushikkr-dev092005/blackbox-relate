import pytest

from ledger import validation


def test_require_positive_accepts_positive():
    assert validation.require_positive(3) == 3


def test_require_positive_rejects_zero():
    with pytest.raises(ValueError):
        validation.require_positive(0)