"""Check the acceptance criteria of demo-target/ before anything depends on it.

Run: python scripts/verify_target.py
Exits non-zero if any criterion fails.
"""
from __future__ import annotations

import filecmp
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from blackbox.astgraph import build_code_graph  # noqa: E402
from blackbox.targetrun import run_pytest  # noqa: E402

TARGET = ROOT / "demo-target"
PRISTINE = ROOT / "demo-target.orig"

# The two candidate fixes, expressed as exact source edits.
OBVIOUS_FIX = ("ledger/money.py",
               'return to_decimal(value).quantize(CENT, rounding=ROUND_HALF_EVEN)\n\n\ndef round_half_up',
               'return to_decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)\n\n\ndef round_half_up')
CALL_SITE_FIX = ("ledger/lineitem.py",
                 "return money.round_money(money.to_decimal(qty) * money.to_decimal(unit_price))",
                 "return money.round_half_up(money.to_decimal(qty) * money.to_decimal(unit_price))")

failures: list[str] = []


def check(ok: bool, msg: str) -> None:
    print(("PASS  " if ok else "FAIL  ") + msg)
    if not ok:
        failures.append(msg)


def fresh_copy(tmp: Path, name: str) -> Path:
    dest = tmp / name
    shutil.copytree(PRISTINE, dest, ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"))
    return dest


def apply(root: Path, edit: tuple[str, str, str]) -> None:
    rel, old, new = edit
    path = root / rel
    text = path.read_text(encoding="utf-8")
    assert text.count(old) == 1, f"edit anchor not found exactly once in {rel}"
    path.write_text(text.replace(old, new), encoding="utf-8")


def module_of(nodeid: str) -> str:
    return nodeid.split("::")[0]


def same_tree(a: Path, b: Path) -> bool:
    cmp = filecmp.dircmp(a, b, ignore=["__pycache__", ".pytest_cache"])
    if cmp.left_only or cmp.right_only or cmp.diff_files or cmp.funny_files:
        return False
    return all(same_tree(a / d, b / d) for d in cmp.common_dirs)


def main() -> int:
    check(PRISTINE.is_dir(), "pristine copy demo-target.orig/ exists")
    if not PRISTINE.is_dir():
        return 1
    check(same_tree(PRISTINE, TARGET), "demo-target/ matches demo-target.orig/ (working tree is reset)")

    with tempfile.TemporaryDirectory(prefix="bbx-verify-") as tmpname:
        tmp = Path(tmpname)

        base = run_pytest(fresh_copy(tmp, "base"))
        total = base.passed + len(base.failed) + len(base.errors)
        check(25 <= total <= 40, f"suite size is 25-40 tests (got {total})")
        check(len(base.failed) >= 3, f"at least 3 tests fail initially (got {len(base.failed)})")
        mods = {module_of(n) for n in base.failed}
        check(len(mods) >= 2, f"failures span at least 2 test modules (got {sorted(mods)})")
        check(not base.errors, "no collection or setup errors")
        initially_failed = set(base.failed)
        initially_green_mods = {m for m in {f"tests/{p.name}" for p in (PRISTINE / "tests").glob("test_*.py")}
                                if m not in mods}

        obvious_root = fresh_copy(tmp, "obvious")
        apply(obvious_root, OBVIOUS_FIX)
        obvious = run_pytest(obvious_root)
        fixed = initially_failed - set(obvious.failed)
        broken = set(obvious.failed) - initially_failed
        check(fixed == initially_failed, "obvious helper fix makes every initially failing test pass")
        broken_mods = {module_of(n) for n in broken}
        check(len(broken) >= 1, f"obvious helper fix turns green tests red ({len(broken)}: {sorted(broken)})")
        check(bool(broken_mods) and broken_mods <= initially_green_mods,
              f"...in modules that were green before ({sorted(broken_mods)})")

        correct_root = fresh_copy(tmp, "correct")
        apply(correct_root, CALL_SITE_FIX)
        correct = run_pytest(correct_root)
        check(correct.green and correct.passed == total, f"call-site fix makes all {total} tests pass")

        graph = build_code_graph(PRISTINE)
        helper, protected, call_site = ("ledger.money.round_money", "ledger.tax.tax_amount",
                                         "ledger.lineitem.line_total")
        h = graph.hops(helper, protected)
        check(h is not None and 1 <= h <= 2, f"helper is {h} call hop(s) from the protected symbol (need 1-2)")
        c = graph.hops(call_site, protected)
        check(c is not None and c <= 3, f"call site is {c} hop(s) from the protected symbol (need <= 3)")

    print()
    if failures:
        print(f"verify_target: {len(failures)} check(s) FAILED")
        return 1
    print("verify_target: all checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
