import shutil
from pathlib import Path

import pytest

from blackbox.gateway import Gateway
from blackbox.seeder import seed_store

REPO = Path(__file__).resolve().parents[1]
TAX_TEST = "tests/test_tax.py::test_tax_rounds_half_even_on_exact_half_cent"


@pytest.fixture(scope="session")
def seeded(tmp_path_factory):
    """A freshly seeded .rl store of the pristine target plus its summary."""
    store = tmp_path_factory.mktemp("seed") / "seed.rl"
    summary = seed_store(REPO / "demo-target", store)
    return store, summary


@pytest.fixture()
def gw(tmp_path, seeded):
    """A gateway on its own copy of the seeded store and of the target working tree."""
    store = tmp_path / "live.rl"
    shutil.copy(seeded[0], store)
    tree = tmp_path / "tree"
    shutil.copytree(REPO / "demo-target", tree, ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"))
    g = Gateway(store, tree)
    g.tree = tree
    yield g
    g.close()


def swap(gw, symbol_id, old, new):
    """Build a new_source for a symbol by text replacement on its current source."""
    src = gw.get_source(symbol_id)["source"]
    assert old in src
    return src.replace(old, new)