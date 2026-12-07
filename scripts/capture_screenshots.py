"""Regenerate the README's screenshots and GIF from the real viewers. Nothing is mocked or drawn by hand.

Needs, for this dev-time step only: Node, `npm install` in viewer/test (playwright-core), a Chrome/Chromium
(CHROME_PATH to override), and Pillow for the GIF (`pip install pillow`; NOT a project dependency).

    python scripts/capture_screenshots.py

Writes docs/img/*.png (stills of both viewers) and docs/media/viewer.gif (the guard demo, one frame per recorded step).
Exit code 77 means "skipped" (no browser or no playwright-core), so a missing tool is never mistaken for a pass.
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STILLS = ["workflow-guard-moment", "workflow-green", "code-graph", "causal-cone", "hazards", "waste-heatmap", "fork-split-view", "ask-the-graph"]


def main() -> int:
    if shutil.which("node") is None:
        print("SKIP: node is not installed")
        return 77
    if not (ROOT / "viewer" / "test" / "node_modules" / "playwright-core").exists():
        print("SKIP: run `npm install` in viewer/test first")
        return 77
    frames = ROOT / "runs" / "frames"
    proc = subprocess.run(["node", str(ROOT / "viewer" / "test" / "capture.mjs"), str(ROOT / "docs" / "img"), str(frames)], cwd=ROOT)
    if proc.returncode != 0:
        return proc.returncode
    missing = [n for n in STILLS if not (ROOT / "docs" / "img" / f"{n}.png").is_file()]
    if missing:
        print("missing stills:", missing)
        return 1
    try:
        import make_gif  # noqa: PLC0415
    except ModuleNotFoundError:
        sys.path.insert(0, str(ROOT / "scripts"))
        import make_gif  # noqa: PLC0415
    try:
        return make_gif.main_from(frames, ROOT / "docs" / "media" / "viewer.gif")
    except ImportError:
        print("Pillow is not installed: stills were written, the GIF was not (pip install pillow)")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
