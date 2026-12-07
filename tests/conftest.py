from pathlib import Path

import pytest

from blackbox.seeder import seed_store

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="session")
def seeded(tmp_path_factory):
    """A freshly seeded .rl store of the pristine target plus its summary."""
    store = tmp_path_factory.mktemp("seed") / "seed.rl"
    summary = seed_store(REPO / "demo-target.orig", store)
    return store, summary