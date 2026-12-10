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


def test_site_urls_are_stamped_with_one_content_hash_so_cached_files_cannot_mix_across_deploys(tmp_path):
    """GitHub Pages sends max-age=600; without this a stale style.css can be paired with a new index.html."""
    import re
    import build_site
    out = build_site.build(tmp_path / "site")
    html = (out / "index.html").read_text(encoding="utf-8")
    versions = set(re.findall(r"\?v=([0-9a-f]{10})", html))
    assert len(versions) == 1
    version = versions.pop()
    for ref in ("./style.css", "./app.js"):
        assert f"{ref}?v={version}" in html
    for name in ("app.js", "iso.js", "db.js"):
        text = (out / name).read_text(encoding="utf-8")
        assert set(re.findall(r"\?v=([0-9a-f]{10})", text)) == {version}, name
        assert not re.search(r"""["']\./[A-Za-z0-9_-]+\.(js|json|css)["']""", text), f"{name} still has an unstamped first-party URL"
    assert "./vendor/relate-wasm/relate.js" in (out / "worker.js").read_text(encoding="utf-8")  # vendored files keep plain paths
    # the stamp is a pure function of the content: building twice gives the same version
    again = build_site.build(tmp_path / "site2")
    assert f"?v={version}" in (again / "index.html").read_text(encoding="utf-8")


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

@pytest.mark.slow
@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_causal_event_graph_browser_suite_in_real_chrome():
    if not (REPO / "viewer" / "test" / "node_modules").exists():
        pytest.skip("run `npm install` in viewer/test to enable the browser tests")
    proc = subprocess.run(["node", str(REPO / "viewer" / "test" / "trace.test.mjs")], capture_output=True, text=True,
                          timeout=600, env={**os.environ, "PYTHON": sys.executable})
    if proc.returncode == 77:
        pytest.skip(proc.stdout.strip())
    assert proc.returncode == 0, proc.stdout + proc.stderr


@pytest.mark.slow
@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_incident_view_browser_suite_in_real_chrome():
    if not (REPO / "viewer" / "test" / "node_modules").exists():
        pytest.skip("run `npm install` in viewer/test to enable the browser tests")
    proc = subprocess.run(["node", str(REPO / "viewer" / "test" / "incident.test.mjs")], capture_output=True, text=True,
                          timeout=600, env={**os.environ, "PYTHON": sys.executable})
    if proc.returncode == 77:
        pytest.skip(proc.stdout.strip())
    assert proc.returncode == 0, proc.stdout + proc.stderr
