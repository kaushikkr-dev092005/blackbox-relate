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
    passed_ids: list[str] = field(default_factory=list)

    def outcome(self, selectors: list[str] | None = None) -> str:
        if selectors == [] or (selectors is None and self.returncode == 5):
            return "no coverage"
        completed = set(self.passed_ids) | set(self.failed)
        if (self.timed_out or self.errors or self.returncode not in (0, 1)
                or not completed or (selectors is not None and completed != set(selectors))):
            return "inconclusive"
        if self.returncode == 1 and self.failed:
            return "failed"
        return "passed" if self.green else "inconclusive"

    @property
    def green(self) -> bool:
        return self.returncode == 0 and not self.failed and not self.errors and not self.timed_out


_SUMMARY = re.compile(r"(\d+) (passed|failed|error|errors)")
_FAIL_LINE = re.compile(r"^(FAILED|ERROR) (\S+?::\S+?)(?: - .*)?$")


def run_pytest(root: Path | str, selectors: list[str] | None = None, timeout: float = 120.0,
               tb: str = "short") -> PytestResult:
    """Run pytest with `root` as the working directory. `selectors` are node ids or paths."""
    if selectors == []:
        return PytestResult(returncode=5, output="No tests selected")
    root = Path(root)
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env.pop("PYTEST_ADDOPTS", None)
    cmd = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", f"--tb={tb}", "-rpfE"]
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
        if line.startswith("PASSED "):
            result.passed_ids.append(line.removeprefix("PASSED ").strip())
        m = _FAIL_LINE.match(line.strip())
        if m:
            (result.failed if m.group(1) == "FAILED" else result.errors).append(m.group(2))
    tail = out.strip().splitlines()[-1] if out.strip() else ""
    for count, kind in _SUMMARY.findall(tail):
        if kind == "passed":
            result.passed = int(count)
    return result


_HEADER = re.compile(r"^_{3,} (.+?) _{3,}$")
_ADDR = re.compile(r"0x[0-9a-fA-F]{6,}")


def _clean(text: str) -> str:
    """Make failure text reproducible across machines: no memory addresses, forward slashes."""
    return _ADDR.sub("0x...", text).replace("\\", "/")

def parse_failures(output: str) -> dict[str, dict]:
    """Map failing node id -> {"message", "stack"} from `pytest --tb=short -rf` output."""
    names: dict[str, str] = {}  # short test name -> node id
    for line in output.splitlines():
        m = _FAIL_LINE.match(line.strip())
        if m and m.group(1) == "FAILED":
            names[m.group(2).split("::")[-1]] = m.group(2)
    blocks: dict[str, list[str]] = {}
    current = None
    for line in output.splitlines():
        h = _HEADER.match(line)
        if h:
            current = h.group(1).split(".")[-1]
            blocks[current] = []
            continue
        if line.startswith("=") and "short test summary" in line:
            current = None
        if current is not None and not line.startswith("="):
            blocks[current].append(line)
    result: dict[str, dict] = {}
    for short, nodeid in names.items():
        body = blocks.get(short, [])
        errs = [ln[1:].strip() for ln in body if ln.startswith("E ")]
        result[nodeid] = {"message": _clean(" | ".join(errs[:2]) or "test failed"),
                          "stack": _clean("\n".join(body).strip())}
    return result