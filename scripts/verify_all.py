"""The reproducibility gate: simulate a fresh clone, install, run the demo, run the tests, verify the recordings.

Usage:
    python scripts/verify_all.py            # fresh clone of this repo's HEAD into a temp dir (needs network for pip), then every check
    python scripts/verify_all.py --here     # run the checks in this working tree, no clone, no install (fast; what `make verify` uses)
    python scripts/verify_all.py --clone-from PATH_OR_URL

Exits non-zero on the first failing stage and prints which one. Works on Windows, macOS and Linux (no bash needed).
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run(stage: str, cmd: list[str], cwd: Path, env: dict | None = None) -> None:
    print(f"\n=== {stage}\n$ {' '.join(cmd)}", flush=True)
    t0 = time.time()
    proc = subprocess.run(cmd, cwd=cwd, env={**os.environ, "DO_NOT_TRACK": "1", **(env or {})})
    if proc.returncode != 0:
        print(f"\nFAILED at stage: {stage} (exit {proc.returncode})", file=sys.stderr)
        raise SystemExit(proc.returncode or 1)
    print(f"--- ok ({time.time() - t0:.1f}s)", flush=True)


def stages(py: str, cwd: Path, full: bool) -> None:
    run("demo target meets its acceptance criteria", [py, "scripts/verify_target.py"], cwd)
    run("verify the guard recording (12 checks)", [py, "-m", "blackbox", "verify", "--store", "stores/demo-flight.rl"], cwd)
    run("verify the causal trace store: hash chain of every run, pinned head hashes", [py, "-m", "blackbox", "verify", "--store", "stores/trace.rl",
                                                                                     "--pin", "stores/trace.pins.json"], cwd)
    run("the capture fixture bundle verifies (hashes, snapshots)", [py, "-m", "blackbox", "capture", "verify", "examples/capture/fixture-bundle"], cwd)
    with tempfile.TemporaryDirectory(prefix="bbx-gate-") as tmp:
        run("the incident bundle builds and verifies in a clean folder", [py, "-m", "blackbox", "bundle", "incident", str(Path(tmp) / "bundle")], cwd)
        run("... and verify says it is intact", [py, "-m", "blackbox", "bundle", "verify", str(Path(tmp) / "bundle")], cwd)
        run("evaluation 1, lost-change attribution (offline)", [py, "-m", "blackbox", "eval", "attribution", "--out", str(Path(tmp) / "attr")], cwd)
        run("evaluation 2, pre-edit coordination (smoke tier)", [py, "-m", "blackbox", "eval", "coordination", "--smoke", "--out", str(Path(tmp) / "coord")], cwd)
        run("evaluation 3, affected-test retrieval (smoke tier)", [py, "-m", "blackbox", "eval", "retrieval", "--smoke", "--out", str(Path(tmp) / "retr")], cwd)
    run("real-agent milestone: store check and offline reconstruction of the recorded trials (no model, no key)", [py, "-m", "blackbox", "milestone", "all"], cwd)
    run("test suite", [py, "-m", "pytest", "-q"], cwd)
    if full:
        run("run the three-agent guard demo from scratch", [py, "-m", "blackbox", "demo"], cwd)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--here", action="store_true", help="check this working tree; no clone, no install")
    ap.add_argument("--clone-from", default=str(ROOT), help="repository to clone (default: this one)")
    args = ap.parse_args()
    if args.here:
        stages(sys.executable, ROOT, full=False)
        print("\nverify_all (--here): all stages passed")
        return 0
    tmp = Path(tempfile.mkdtemp(prefix="bbx-verify-all-"))
    try:
        repo = tmp / "repo"
        run("fresh clone", ["git", "clone", "-q", args.clone_from, str(repo)], tmp)
        venv = tmp / "venv"
        run("fresh virtual environment", [sys.executable, "-m", "venv", str(venv)], tmp)
        py = str(venv / ("Scripts" if os.name == "nt" else "bin") / ("python.exe" if os.name == "nt" else "python"))
        run("pip install -e .", [py, "-m", "pip", "install", "-q", "-e", "."], repo)
        run("doctor", [py, "-m", "blackbox", "doctor"], repo)
        stages(py, repo, full=True)
        print("\nverify_all: all stages passed in a fresh clone")
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
