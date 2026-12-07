import math

from blackbox.embedding import DIM, embed, fnv1a


def test_fnv1a_known_values():
    assert fnv1a("") == 0x811C9DC5
    assert fnv1a("a") == 0xE40C292C


def test_embedding_is_deterministic_normalised_and_sized():
    v = embed("AssertionError: assert Decimal('0.13') == Decimal('0.12')")
    assert len(v) == DIM and v == embed("AssertionError: assert Decimal('0.13') == Decimal('0.12')")
    assert abs(math.sqrt(sum(x * x for x in v)) - 1.0) < 1e-4


def test_similar_text_scores_higher_than_unrelated_text():
    def cos(a, b):
        return sum(x * y for x, y in zip(a, b))
    base = embed("rounding half even tax amount assertion error")
    assert cos(base, embed("tax amount rounding half even failure")) > cos(base, embed("network socket timeout retry"))


def test_empty_text_is_the_zero_vector():
    assert embed("") == [0.0] * DIM