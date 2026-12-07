"""An in-memory file map that can be materialised to disk and tested with the real `pytest`."""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from blackbox.trace.model import TestOutcome, parse_pytest, sha256


def load_tree(root: Path) -> dict[str, str]:
    """All text files of a project tree, as {posix relative path: content}."""
    files = {}
    for path in sorted(root.rglob("*")):
        if path.is_file() and "__pycache__" not in path.parts and path.suffix in (".py", ".ini", ".md", ".txt", ".cfg", ".toml"):
            files[path.relative_to(root).as_posix()] = path.read_text(encoding="utf-8")
    return files


def digest(files: dict[str, str]) -> str:
    """A hash of the whole tree: identical workspaces always give identical test results."""
    return sha256("\n".join(f"{p}\0{sha256(c)}" for p, c in sorted(files.items())))


def run_pytest(files: dict[str, str], timeout: float = 120.0) -> tuple[TestOutcome, float]:
    """Materialise `files` in a temp dir and run the real test suite. Returns (outcome, wall seconds)."""
    with tempfile.TemporaryDirectory(prefix="bbx-ws-") as tmp:
        root = Path(tmp)
        for rel, content in files.items():
            target = root / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            with open(target, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(content)
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", COLUMNS="400", NO_COLOR="1")
        env.pop("PYTEST_ADDOPTS", None)
        t0 = time.perf_counter()
        proc = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--tb=line", "-rA"],
                              cwd=root, env=env, capture_output=True, text=True, timeout=timeout)
        elapsed = time.perf_counter() - t0
        return parse_pytest(proc.stdout + proc.stderr, str(root)), elapsed
