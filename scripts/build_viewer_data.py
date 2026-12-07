"""Write viewer/queries.json from blackbox.queries.PRESETS, so the viewer shows exactly the tested Cypher.

Run: python scripts/build_viewer_data.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from blackbox.queries import PRESETS  # noqa: E402

OUT = ROOT / "viewer" / "queries.json"


def render() -> str:
    return json.dumps({"presets": PRESETS}, indent=1, ensure_ascii=False) + "\n"


if __name__ == "__main__":
    OUT.write_text(render(), encoding="utf-8")
    print(f"wrote {OUT}")