"""Assemble docs/media/viewer.gif from the PNG frames written by viewer/test/frames.mjs.

Dev-time asset tool: needs Pillow (`pip install pillow`), which is NOT a dependency of the project.
Run: python scripts/make_gif.py [frames_dir] [out.gif]
"""
from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
WIDTH = 1000
HOLD_MS = 1700


def main() -> int:
    frames_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "runs" / "frames"
    out = Path(sys.argv[2]) if len(sys.argv) > 2 else ROOT / "docs" / "media" / "viewer.gif"
    paths = sorted(frames_dir.glob("*.png"))
    if not paths:
        raise SystemExit(f"no frames in {frames_dir}")
    images = []
    for p in paths:
        im = Image.open(p).convert("RGB")
        im = im.resize((WIDTH, round(im.height * WIDTH / im.width)), Image.LANCZOS)
        images.append(im.quantize(colors=96, method=Image.MEDIANCUT, dither=Image.NONE))
    out.parent.mkdir(parents=True, exist_ok=True)
    durations = [HOLD_MS] * len(images)
    durations[-1] = 3200
    images[0].save(out, save_all=True, append_images=images[1:], duration=durations, loop=0, optimize=True, disposal=1)
    print(f"wrote {out} ({out.stat().st_size / 1e6:.2f} MB, {len(images)} frames)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
