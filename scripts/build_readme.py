"""Generate README.md from docs/README.md.in, pasting in real output so the README cannot drift from the code.

Substituted at build time: every Cypher statement (from blackbox.queries.PRESETS), the output of
`python -m blackbox replay` and `python -m blackbox verify` on the committed recording, and the store size.
Run: python scripts/build_readme.py          (tests/test_docs.py fails if README.md is stale)
"""
from __future__ import annotations

import contextlib
import io
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from blackbox.queries import PRESETS  # noqa: E402
from blackbox.replay import print_timeline  # noqa: E402
from blackbox.verify import run_verify  # noqa: E402

FLIGHT = ROOT / "stores" / "demo-flight.rl"


def captured(fn, *args) -> str:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        fn(*args)
    return buf.getvalue().rstrip("\n")


def render() -> str:
    text = (ROOT / "docs" / "README.md.in").read_text(encoding="utf-8")
    subs = {
        "RL_KB": f"{FLIGHT.stat().st_size / 1024:.0f}",
        "REPLAY": captured(print_timeline, str(FLIGHT)),
        "VERIFY": captured(run_verify, FLIGHT),
    }
    for key, preset in PRESETS.items():
        subs[key] = "```cypher\n" + preset["cypher"] + "\n```"
        subs[f"{key}_ABOUT"] = preset["about"]
    for key, value in subs.items():
        text = text.replace("{{" + key + "}}", value)
    left = [w for w in text.split() if w.startswith("{{") and w.endswith("}}")]
    if left:
        raise SystemExit(f"unreplaced placeholders: {left}")
    return text


if __name__ == "__main__":
    (ROOT / "README.md").write_text(render(), encoding="utf-8", newline="\n")
    print("wrote README.md")