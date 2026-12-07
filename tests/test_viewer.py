"""Viewer data stays in sync with the Python source of truth, and the browser suite passes."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))


def test_queries_json_is_generated_from_the_tested_presets():
    import build_viewer_data
    assert (REPO / "viewer" / "queries.json").read_text(encoding="utf-8") == build_viewer_data.render(), \
        "run: python scripts/build_viewer_data.py"
    from blackbox.queries import PRESETS
    assert set(json.loads((REPO / "viewer" / "queries.json").read_text(encoding="utf-8"))["presets"]) == set(PRESETS)


def test_site_build_layout_for_github_pages(tmp_path):
    import build_site
    out = build_site.build(tmp_path / "site")
    assert (out / "index.html").is_file() and (out / "data" / "demo-flight.graph.json").is_file()
    assert (out / ".nojekyll").is_file() and not (out / "test").exists()
    assert './data/demo-flight.graph.json' in (out / "index.html").read_text(encoding="utf-8")
    assert (out / "vendor" / "relate-wasm" / "relate_bg.wasm").is_file()


def test_graph_json_next_to_the_viewer_is_current_with_the_recording():
    from blackbox.export import export_graph_json
    flight = REPO / "stores" / "demo-flight.rl"
    if not flight.exists():
        pytest.skip("no recording")
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        fresh = export_graph_json(flight, Path(tmp) / "g.json")
    committed = json.loads((REPO / "stores" / "demo-flight.graph.json").read_text(encoding="utf-8"))
    assert committed["checksum"] == fresh["checksum"], "stores/demo-flight.graph.json is stale: run python -m blackbox export"


@pytest.mark.slow
@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_browser_suite_in_real_chrome_over_python_http_server():
    if not (REPO / "viewer" / "test" / "node_modules").exists():
        pytest.skip("run `npm install` in viewer/test to enable the browser tests")
    proc = subprocess.run(["node", str(REPO / "viewer" / "test" / "browser.test.mjs")], capture_output=True, text=True,
                          timeout=600, env={**os.environ, "PYTHON": sys.executable})
    if proc.returncode == 77:
        pytest.skip(proc.stdout.strip())
    assert proc.returncode == 0, proc.stdout + proc.stderr