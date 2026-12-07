"""Assemble the static GitHub Pages site into _site/: the viewer at the site root plus the recording under data/.

Run: python scripts/build_site.py [out_dir]
The viewer reads the recording URL from <meta name="blackbox-graph">; for the site it points at ./data/.
"""
from __future__ import annotations

import hashlib
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPO_META = 'content="../stores/demo-flight.graph.json"'
SITE_META = 'content="./data/demo-flight.graph.json"'
# "./name.ext" in a script (import specifier, fetch, new URL) and href/src attributes in the page. Paths with a second
# slash (./vendor/...) do not match on purpose: vendored libraries only change with a version bump listed in VENDOR.md.
JS_REF = re.compile(r"""(["'])(\./[A-Za-z0-9_-]+\.(?:js|json|css))\1""")
HTML_REF = re.compile(r"""(href|src)="(\./[A-Za-z0-9_-]+\.(?:js|css))\"""")


def stamp(out: Path) -> str:
    """Append ?v=<content hash> to every first-party asset URL in the site and return the version.

    GitHub Pages serves every file with `Cache-Control: max-age=600` and offers no way to change that, so a browser that
    visited the previous deploy can pair a fresh index.html with a stale style.css or module. A content hash in each URL
    makes every deploy a new set of URLs, so old and new files can never be mixed.
    """
    files = sorted(p for p in out.iterdir() if p.is_file() and p.suffix in {".html", ".js", ".css", ".json"})
    digest = hashlib.sha256()
    for path in files:
        digest.update(path.name.encode() + b"\0" + path.read_bytes().replace(b"\r\n", b"\n"))
    version = digest.hexdigest()[:10]
    for path in files:
        text = path.read_text(encoding="utf-8")
        if path.suffix == ".html":
            text = HTML_REF.sub(lambda m: f'{m.group(1)}="{m.group(2)}?v={version}"', text)
        elif path.suffix == ".js":
            text = JS_REF.sub(lambda m: f"{m.group(1)}{m.group(2)}?v={version}{m.group(1)}", text)
        else:
            continue
        path.write_text(text, encoding="utf-8", newline="\n")
    return version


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
    stamp(out)
    return out


if __name__ == "__main__":
    target = build(Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "_site")
    size = sum(f.stat().st_size for f in target.rglob("*") if f.is_file())
    print(f"built {target} ({size / 1e6:.1f} MB)")