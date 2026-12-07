"""Locating the `relate` CLI and running `relate clone`."""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

INSTALL_HELP = (
    "The `relate` CLI was not found on PATH. Install it:\n"
    "  macOS/Linux: curl -sSfL https://relatedb.ai/install.sh | bash\n"
    "  Windows    : irm https://relatedb.ai/install.ps1 | iex   (then open a NEW terminal so PATH updates)"
)


def find_relate() -> str | None:
    found = shutil.which("relate")
    if found:
        return found
    candidates = [Path.home() / ".local" / "bin" / "relate",
                  Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "relate" / "relate.exe"]
    return next((str(p) for p in candidates if p.is_file()), None)


def env() -> dict:
    e = dict(os.environ)
    e.setdefault("DO_NOT_TRACK", "1")  # no CLI telemetry from our own invocations
    return e


def clone(source: Path | str, dest: Path | str) -> None:
    exe = find_relate()
    if not exe:
        raise RuntimeError(INSTALL_HELP)
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        shutil.rmtree(dest) if dest.is_dir() else dest.unlink()
    proc = subprocess.run([exe, "clone", str(source), str(dest)], capture_output=True, text=True, env=env())
    if proc.returncode != 0:
        raise RuntimeError(f"relate clone failed (exit {proc.returncode}): {proc.stdout}{proc.stderr}")