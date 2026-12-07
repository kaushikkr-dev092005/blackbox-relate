"""Run the demo target's pytest suite in a subprocess and parse the result."""
from __future__ import annotations

import os
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class PytestResult:
    returncode: int
    passed: int = 0
    failed: list[str] = field(default_factory=list)  # node ids
    errors: list[str] = field(default_factory=list)
    output: str = ""
    timed_out: bool = False

    @property
    def green(self) -> bool:
        return self.returncode == 0 and not self.failed and not self.errors and not self.timed_out


_SUMMARY = re.compile(r"(\d+) (passed|failed|error|errors)")
_FAIL_LINE = re.compile(r"^(FAILED|ERROR) (\S+?::\S+?)(?: - .*)?$")


def run_pytest(root: Path | str, selectors: list[str] | None = None, timeout: float = 120.0,
               tb: str = "short") -> PytestResult:
    """Run pytest with `root` as the working directory. `selectors` are node ids or paths."""
    root = Path(root)
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env.pop("PYTEST_ADDOPTS", None)
    cmd = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", f"--tb={tb}", "-rfE"]
    cmd += selectors or []
    try:
        proc = subprocess.run(cmd, cwd=root, env=env, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        out = (exc.stdout or b"")
        out = out.decode("utf-8", "replace") if isinstance(out, bytes) else out
        return PytestResult(returncode=-1, output=out, timed_out=True)
    out = proc.stdout + proc.stderr
    result = PytestResult(returncode=proc.returncode, output=out)
    for line in out.splitlines():
        m = _FAIL_LINE.match(line.strip())
        if m:
            (result.failed if m.group(1) == "FAILED" else result.errors).append(m.group(2))
    tail = out.strip().splitlines()[-1] if out.strip() else ""
    for count, kind in _SUMMARY.findall(tail):
        if kind == "passed":
            result.passed = int(count)
    return result
