import pytest

from blackbox.edits import EditError, locate, replace_symbol, source_of

SRC = '''"""m"""
import os


class Box:
    def size(self):
        return 1

    def label(self):
        return "box"


def helper(x):
    return x + 1
'''


def test_replace_method_keeps_indentation_and_neighbours():
    new, before, after = replace_symbol(SRC, "pkg/m.py", "pkg.m.Box.size", "def size(self):\n    return 2\n")
    assert "        return 2" in new and 'return "box"' in new and before != after
    assert source_of(new, locate(new, "pkg/m.py", "pkg.m.Box.size")).strip().endswith("return 2")


def test_replace_function_only_touches_that_function():
    new, _, _ = replace_symbol(SRC, "pkg/m.py", "pkg.m.helper", "def helper(x):\n    return x + 2\n")
    assert new.count("return x + 2") == 1 and "class Box" in new


@pytest.mark.parametrize("bad", ["def other(x):\n    return x\n", "x = 1\n", "def helper(:\n"])
def test_invalid_replacements_are_refused(bad):
    with pytest.raises(EditError):
        replace_symbol(SRC, "pkg/m.py", "pkg.m.helper", bad)