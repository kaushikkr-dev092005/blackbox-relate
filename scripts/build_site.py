"""Assemble the static GitHub Pages site into _site/: the viewer at the site root plus the recording under data/.

Run: python scripts/build_site.py [out_dir]
The viewer reads the recording URL from <meta name="blackbox-graph">; for the site it points at ./data/.
"""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPO_META = 'content="../stores/demo-flight.graph.json"'
SITE_META = 'content="./data/demo-flight.graph.json"'


def build(out: Path) -> Path:
    if out.exists():
        shutil.rmtree(out)
    shutil.copytree(ROOT / "viewer", out, ignore=shutil.ignore_patterns("test", "node_modules", "__pycache__"))
    (out / "data").mkdir(exist_ok=True)  # viewer/data/ already holds the trace viewer data
    shutil.copy(ROOT / "stores" / "demo-flight.graph.json", out / "data" / "demo-flight.graph.json")
    index = out / "index.html"
    html = index.read_text(encoding="utf-8")
    if REPO_META not in html:
        raise SystemExit("viewer/index.html no longer contains the expected <meta name=blackbox-graph> value")
    index.write_text(html.replace(REPO_META, SITE_META), encoding="utf-8")
    (out / ".nojekyll").write_text("", encoding="utf-8")
    return out


if __name__ == "__main__":
    target = build(Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "_site")
    size = sum(f.stat().st_size for f in target.rglob("*") if f.is_file())
    print(f"built {target} ({size / 1e6:.1f} MB)")