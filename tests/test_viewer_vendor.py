"""The vendored libraries must be exactly what VENDOR.md says, and the viewer must not reach for the network."""
import hashlib
import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
VIEWER = REPO / "viewer"
VENDOR = VIEWER / "vendor"


def listed_hashes() -> dict[str, str]:
    text = (VENDOR / "VENDOR.md").read_text(encoding="utf-8")
    block = re.search(r"SHA-256 of every vendored file.*?```\n(.*?)```", text, re.S).group(1)
    return {m.group(2): m.group(1) for m in re.finditer(r"^([0-9a-f]{64})  (\S+)$", block, re.M)}


def test_every_vendored_file_matches_its_recorded_sha256_and_none_is_unlisted():
    listed = listed_hashes()
    actual = {p.relative_to(VENDOR).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
              for p in VENDOR.rglob("*") if p.is_file() and p.name != "VENDOR.md"}
    assert actual == listed


def test_required_relate_assets_are_vendored():
    for rel in ("relate.js", "relate_bg.wasm", "trap.js", "opfs.js", "LICENSE-APACHE-2.0.txt"):
        assert (VENDOR / "relate-wasm" / rel).is_file(), rel
    assert list((VENDOR / "relate-wasm" / "snippets").rglob("opfs.js"))
    assert (VENDOR / "cytoscape" / "cytoscape.esm.min.js").is_file() and (VENDOR / "cytoscape" / "LICENSE").is_file()


def test_relate_js_imports_only_relative_vendored_files():
    src = (VENDOR / "relate-wasm" / "relate.js").read_text(encoding="utf-8")
    for spec in re.findall(r"from '([^']+)'", src):
        assert spec.startswith("./"), spec
        assert (VENDOR / "relate-wasm" / spec).is_file(), spec


def test_viewer_code_has_no_cdn_or_remote_urls_and_no_bundler_files():
    for path in [*VIEWER.glob("*.js"), *VIEWER.glob("*.html"), *VIEWER.glob("*.css")]:
        text = path.read_text(encoding="utf-8")
        assert not re.search(r"https?://(?!www\.w3\.org|localhost)", text), f"{path.name} references a remote URL"
        assert "node_modules" not in text, path.name
    assert not (VIEWER / "package.json").exists(), "the viewer itself must not need npm"
    assert not list(VIEWER.glob("vite.config.*")) and not list(VIEWER.glob("webpack.config.*"))


def test_cytoscape_is_the_esm_build():
    text = (VENDOR / "cytoscape" / "cytoscape.esm.min.js").read_bytes()[-300:].decode("utf-8", "replace")
    assert "export{" in text and "3.35.0" in text


def test_versions_in_vendor_md_match_the_package_manifests():
    import json
    md = (VENDOR / "VENDOR.md").read_text(encoding="utf-8")
    assert json.loads((VENDOR / "relate-wasm" / "package.json").read_text())["version"] == "1.5.0" and "| 1.5.0 |" in md
    assert json.loads((VENDOR / "cytoscape" / "package.json").read_text())["version"] == "3.35.0" and "| 3.35.0 |" in md