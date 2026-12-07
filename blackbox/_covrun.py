"""Subprocess entry point: run the target's tests under coverage.py with one context per test.

Usage: python -m blackbox._covrun TARGET_DIR OUT_JSON [PACKAGE]

Writes {"tests": {nodeid: outcome}, "covered": {nodeid: {relpath: [line, ...]}}}.
Lines executed outside any test (module imports) land in the empty context and are dropped.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path


def main(argv: list[str]) -> int:
    target = Path(argv[0]).resolve()
    out = Path(argv[1]).resolve()
    package = argv[2] if len(argv) > 2 else "ledger"
    sys.dont_write_bytecode = True
    os.chdir(target)
    sys.path.insert(0, str(target))

    import coverage
    import pytest

    cov = coverage.Coverage(data_file=None, source=[str(target / package)])
    outcomes: dict[str, str] = {}

    class ContextPlugin:
        def pytest_runtest_setup(self, item):
            cov.switch_context(item.nodeid)

        def pytest_runtest_logreport(self, report):
            if report.when == "call" or (report.when == "setup" and report.outcome != "passed"):
                outcomes[report.nodeid] = report.outcome

    cov.start()
    try:
        pytest.main(["-q", "-p", "no:cacheprovider", "--tb=no"],
                    plugins=[ContextPlugin()])
    finally:
        cov.stop()

    data = cov.get_data()
    covered: dict[str, dict[str, list[int]]] = {}
    for filename in data.measured_files():
        rel = Path(filename).resolve().relative_to(target).as_posix()
        for line, contexts in data.contexts_by_lineno(filename).items():
            for ctx in contexts:
                if not ctx:
                    continue
                covered.setdefault(ctx, {}).setdefault(rel, []).append(line)
    for ctx in covered:
        for rel in covered[ctx]:
            covered[ctx][rel] = sorted(set(covered[ctx][rel]))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"tests": outcomes, "covered": covered}), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
