"""Generate README.md from docs/README.md.in, pasting in real output so the README cannot drift from the code.

Substituted at build time: every Cypher statement (from blackbox.queries.PRESETS), the output of
`python -m blackbox timeline` and `python -m blackbox verify` on the committed recording, and the store size.
Run: python scripts/build_readme.py          (tests/test_docs.py fails if README.md is stale)
"""
from __future__ import annotations

import contextlib
import io
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from blackbox.queries import PRESETS  # noqa: E402
from blackbox.store import open_store  # noqa: E402
from blackbox.trace import hazards, incident  # noqa: E402
from blackbox.timeline import print_timeline  # noqa: E402
from blackbox.verify import run_verify  # noqa: E402

FLIGHT = ROOT / "stores" / "demo-flight.rl"
TRACE = ROOT / "stores" / "trace.rl"


def cli(*args: str, head: int | None = None, ok: tuple = (0,)) -> str:
    """The real output of `python -m blackbox <args>`, run on the committed stores, so the README shows what the code prints."""
    env = {**os.environ, "DO_NOT_TRACK": "1", "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
    proc = subprocess.run([sys.executable, "-m", "blackbox", *args], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", env=env)
    if proc.returncode not in ok:
        raise SystemExit(f"`blackbox {' '.join(args)}` failed ({proc.returncode}):\n{proc.stdout}{proc.stderr}")
    lines = proc.stdout.rstrip("\n").splitlines()
    return "\n".join(lines[:head] if head else lines)


def captured(fn, *args) -> str:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        fn(*args)
    return buf.getvalue().rstrip("\n")


def incident_table() -> str:
    """The four choices as the store answers them (the same summaries the incident view and `blackbox reproduce` show)."""
    conn = open_store(TRACE, read_only=True)
    try:
        lines = ["| Choice | Final failures | Named test changes | Original events re-executed / reused / removed / inserted | Events in the replay |", "|---|---:|---|---|---:|"]
        for c in incident.CHOICES:
            s = incident.summarise(conn, c)
            flips = "<br>".join(f"`{f['test']}`" for f in s.get("flips", [])) or "none"
            k = s.get("counts")
            cost = f"{k['rerun']} of {k['original']} ({100 * k['rerun'] / k['original']:.1f}%) / {k['reused']} / {k['removed']} / {k['inserted']}" if k else "not a replay"
            lines.append(f"| {c['title']} | {s['failures']} of {s['tests']} | {flips} | {cost} | {k['replay'] if k else incident.rows(conn, 'MATCH (r:Run {id: $r}) RETURN r.events AS n', r=c['run'])[0]['n']} |")
        return "\n".join(lines)
    finally:
        conn.close()


def control_table() -> str:
    conn = open_store(TRACE, read_only=True)
    try:
        lines = ["| Case | Read freshness | Effect at the write | State at the end | Conclusion |", "|---|---|---|---|---|"]
        for ctl in incident.CONTROLS.values():
            a = max(incident.rows(conn, incident.QUERIES["assessments"], run=ctl["run"]), key=lambda r: r["write_seq"])
            lines.append(f"| {ctl['title']} (`{ctl['run']}`) | {a['freshness']} | {a['effect'] or 'not assessed'} | {a['end_state'] or 'unknown'} | {a['verdict'].replace('_', ' ')} |")
        return "\n".join(lines)
    finally:
        conn.close()


def render() -> str:
    text = (ROOT / "docs" / "README.md.in").read_text(encoding="utf-8")
    subs = {
        "RL_KB": f"{FLIGHT.stat().st_size / 1024:.0f}",
        "TRACE_KB": f"{TRACE.stat().st_size / 1024:.0f}",
        "TRACE_RUNS": cli("runs"),
        "TRACE_BLAME": cli("blame", "planted", "--top", "3"),
        "TRACE_HAZARDS": cli("hazards", "planted", "--no-write", ok=(0, 3)),   # exits 3 when it finds hazards, by design (see blackbox/trace/cli.py)
        "TRACE_DIFF": cli("diff", "planted", "fix-race-replay", head=9),
        "TRACE_WASTE": cli("waste", "planted"),
        "TRACE_VERIFY": cli("verify", "--store", "stores/trace.rl", "--pin", "stores/trace.pins.json"),
        "STALE_READS": hazards.STALE_READS.strip("\n"),
        "INCIDENT_TABLE": incident_table(), "CONTROL_TABLE": control_table(), "REPRODUCE_BOTH": cli("reproduce", "both"),
        "REPLAY": captured(print_timeline, str(FLIGHT)),
        # The canonical checksum covers step timestamps, so it changes whenever `demo` regenerates the recording.
        # Mask just that hash so running `demo` does not make the README (and its freshness test) stale.
        "VERIFY": re.sub(r"checksum [0-9a-f]{12}\.\.\.", "checksum <sha256 of this recording>...", captured(run_verify, FLIGHT)),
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