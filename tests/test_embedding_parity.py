import json
import shutil
import subprocess
from pathlib import Path

import pytest

from blackbox.embedding import embed, fnv1a

REPO = Path(__file__).resolve().parents[1]
DATA = json.loads((REPO / "tests" / "data" / "embedding_vectors.json").read_text(encoding="utf-8"))


def test_python_embedding_matches_the_shared_vectors():
    for text, expected in DATA["vectors"]:
        assert embed(text) == expected, text
    for text, expected in DATA["hashes"]:
        assert fnv1a(text) == expected, text


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_javascript_embedding_matches_the_same_vectors():
    proc = subprocess.run(["node", str(REPO / "viewer" / "test" / "embedding.test.mjs")], capture_output=True,
                          text=True, timeout=60)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "embedding parity OK" in proc.stdout