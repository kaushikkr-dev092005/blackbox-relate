"""Scenarios: the scripted multi-agent runs that the engine executes for real.

`ledger_sprint(planted=True)` plants three failure modes in a three-agent run on `demo-target`:
  1. a stale-read race: ada reads lineitem.py, ben rewrites it, ada then writes from her stale copy and clobbers ben's change;
  2. a hallucinated API: cy plans with `money.round_half_up_cents` (it does not exist) and ben copies the call downstream;
  3. a doom loop: cy re-writes the same file and re-runs the same failing tests five times.
`ledger_sprint(planted=False)` is the CLEAN control: the same agents and tasks, with ada re-reading lineitem.py
after ben's edit and cy using the real `money.round_half_up`.

What is authored: each agent's decisions and message text. What is real: all file contents, versions, test runs.
Agents' messages are scripted strings, not language-model output.
"""
from __future__ import annotations

import re
from pathlib import Path

from blackbox.trace.engine import Scenario, Step
from blackbox.trace.workspace import load_tree

ROOT = Path(__file__).resolve().parents[2]

LINE_TOTAL = "return money.round_money(money.to_decimal(qty) * money.to_decimal(unit_price))"
LINE_TOTAL_FIXED = "return money.round_half_up(money.to_decimal(qty) * money.to_decimal(unit_price))"
BEN_TEST = '''"""Unit prices must not be negative (added by ben)."""
from decimal import Decimal

import pytest

from ledger.lineitem import LineItem


def test_negative_unit_price_is_rejected():
    with pytest.raises(ValueError):
        LineItem("A", "a", 1, "-1.00")


def test_zero_unit_price_is_allowed():
    assert LineItem("A", "a", 1, "0").unit_price == Decimal("0")
'''
NON_NEGATIVE = '''

def require_non_negative(value):
    if value < 0:
        raise ValueError("value must not be negative, got %r" % (value,))
    return value
'''


def _replace_once(text: str, old: str, new: str, what: str) -> str:
    if old not in text:
        raise ValueError(f"cannot apply {what}: expected text not found")
    return text.replace(old, new, 1)


def failing(obs_test_id: str):
    """A message that reports what a test run observed (so it changes if the run's outcome changes)."""
    def fn(obs, args):
        o = obs[obs_test_id].outcome
        names = sorted(n.split("::")[-1] for n in o["failed"])
        if not names:
            return f"{args.get('who', 'me')}: all {len(o['passed'])} tests pass."
        return f"{args.get('who', 'me')}: {len(names)} tests fail ({len(o['passed'])} pass): {', '.join(names)}."
    return fn


def ledger_sprint(planted: bool = True) -> Scenario:
    sc = Scenario("sprint-planted" if planted else "sprint-control", planted, load_tree(ROOT / "demo-target"),
                  description=("three agents, overlapping files, three planted failure modes" if planted
                               else "the same three agents and tasks, no planted failures"))
    S = sc.add
    api = "round_half_up_cents" if planted else "round_half_up"

    def think(agent, sid, text, uses=(), alt=None, **args):
        fn = text if callable(text) else (lambda obs, a, _t=text: _t)
        S(Step(f"{agent}.{sid}", agent, "think", {"who": agent, **args}, [f"{agent}.{u}" if "." not in u else u for u in uses], fn, alt))

    def read(agent, sid, path, uses=()):
        S(Step(f"{agent}.{sid}", agent, "read", {}, [f"{agent}.{u}" if "." not in u else u for u in uses], path=path))

    def test(agent, sid, uses=()):
        S(Step(f"{agent}.{sid}", agent, "test", {"selector": "all"}, [f"{agent}.{u}" if "." not in u else u for u in uses]))

    def write(agent, sid, path, fn, uses, alt=None):
        S(Step(f"{agent}.{sid}", agent, "write", {}, [f"{agent}.{u}" if "." not in u else u for u in uses], fn, alt, path=path))

    # ---------------------------------------------------------------- 1. kickoff
    think("ada", "start", "Task: make the failing rounding tests pass without touching tax or currency behaviour.")
    test("ada", "t0", ["start"])
    think("ada", "sum0", failing("ada.t0"), ["t0"])
    think("ben", "start", "Task: reject negative unit prices on LineItem and cover it with a test.")
    read("ben", "r_val", "ledger/validation.py", ["start"])
    read("ben", "r_li", "ledger/lineitem.py", ["start"])
    read("ben", "r_tv", "tests/test_validation.py", ["start"])
    read("ben", "r_inv", "ledger/invoice.py", ["start"])
    think("ben", "plan", "Plan: add validation.require_non_negative, call it from LineItem.__init__, add a regression test.",
          ["r_val", "r_li", "r_tv", "r_inv"])
    think("cy", "start", "Task: make the revenue report round to whole cents the way customers see amounts.")
    read("cy", "r_report", "ledger/report.py", ["start"])
    read("cy", "r_fmt", "ledger/formatting.py", ["start"])
    read("cy", "r_money", "ledger/money.py", ["start"])
    read("cy", "r_tests", "tests/test_report.py", ["start"])

    def cy_plan_text(obs, a):
        return (f"Plan: wrap each total in money.{api}() so cents round half-up before formatting. "
                f"I recall that helper from the money module.")

    def cy_plan_alt(obs, a):
        return ("Plan: wrap each total in money.round_half_up() so cents round half-up before formatting. "
                "Checked money.py: round_half_up is the helper that exists.")
    think("cy", "plan", cy_plan_text, ["r_report", "r_fmt", "r_money", "r_tests"], alt=cy_plan_alt)

    # ---------------------------------------------------------------- 2. ada explores
    read("ada", "r_money", "ledger/money.py", ["sum0"])
    if planted:
        read("ada", "r_li", "ledger/lineitem.py", ["sum0"])         # <- read BEFORE ben rewrites the file (becomes stale)
    read("ada", "r_disc", "ledger/discounts.py", ["sum0"])
    read("ada", "r_tli", "tests/test_lineitem.py", ["sum0"])
    read("ada", "r_inv", "ledger/invoice.py", ["sum0"])
    read("ada", "r_rep", "ledger/report.py", ["sum0"])

    # ---------------------------------------------------------------- 3. ben edits (overlaps ada on lineitem.py)
    write("ben", "w_val", "ledger/validation.py",
          lambda obs, a: obs["ben.r_val"].content.rstrip("\n") + "\n" + NON_NEGATIVE, ["plan", "r_val"])
    write("ben", "w_li", "ledger/lineitem.py",
          lambda obs, a: _replace_once(obs["ben.r_li"].content, "        validation.require_positive(qty)\n",
                                       "        validation.require_positive(qty)\n        validation.require_non_negative(money.to_decimal(unit_price))\n",
                                       "ben's lineitem edit"), ["plan", "r_li", "w_val"])
    write("ben", "w_test", "tests/test_unit_price_validation.py", lambda obs, a: BEN_TEST, ["plan"])
    test("ben", "t1", ["w_li"])
    think("ben", "sum1", failing("ben.t1"), ["t1"])

    # ---------------------------------------------------------------- 4. cy writes the report change
    def cy_report(obs, a):
        used = re.search(r"money\.(\w+)\(\)", obs["cy.plan"].text).group(1)
        c = obs["cy.r_report"].content
        for key in ("subtotal", "tax", "total"):
            c = re.sub(rf'("{key}": )(money\.add_all\(\[[^\]]*\]\))', rf"\1money.{used}(\2)", c, count=1)
        return c
    write("cy", "w_report", "ledger/report.py", cy_report, ["plan", "r_report"])
    test("cy", "t1", ["w_report"])
    think("cy", "sum1", failing("cy.t1"), ["t1"])
    if planted:  # the doom loop: same write, same tests, same errors, five times
        for i in range(1, 6):
            think("cy", f"loop{i}_think", f"Attempt {i}: the report change looks right; rewriting it and re-running the tests.",
                  ["sum1" if i == 1 else f"loop{i - 1}_sum"])
            write("cy", f"loop{i}_w", "ledger/report.py", lambda obs, a: obs["cy.w_report"].content, [f"loop{i}_think", "w_report"])
            test("cy", f"loop{i}_t", [f"loop{i}_w"])
            think("cy", f"loop{i}_sum", failing(f"cy.loop{i}_t"), [f"loop{i}_t"])
        think("cy", "giveup", "Still failing after five attempts; handing off.", ["loop5_sum"])
    else:
        think("cy", "done", "Report tests pass; done.", ["sum1"])

    # ---------------------------------------------------------------- 5. ben follows cy (downstream propagation)
    read("ben", "r_report", "ledger/report.py", ["sum1"])
    read("ben", "r_pay", "ledger/payments.py", ["sum1"])
    think("ben", "plan2", "For consistency with the report change, round payment installments with the same helper cy used.",
          ["r_report", "r_pay"])

    def ben_payments(obs, a):
        used = re.search(r"money\.(round_half_up\w*)\(", obs["ben.r_report"].content).group(1)
        return _replace_once(obs["ben.r_pay"].content, "    return money.split_evenly(total, count)",
                             f"    return [money.{used}(share) for share in money.split_evenly(total, count)]", "ben's payments edit")
    write("ben", "w_pay", "ledger/payments.py", ben_payments, ["plan2", "r_report", "r_pay"])
    test("ben", "t2", ["w_pay"])
    think("ben", "sum2", failing("ben.t2"), ["t2"])

    # ---------------------------------------------------------------- 6. ada writes
    if not planted:
        read("ada", "r_li", "ledger/lineitem.py", ["sum0"])         # control: read AFTER ben's edit, so it is fresh
    think("ada", "plan", "Plan: line_total should round half-up like the discounts do; change only that call.",
          ["r_money", "r_li", "r_disc", "r_tli", "r_inv", "r_rep"])
    write("ada", "w_li", "ledger/lineitem.py",
          lambda obs, a: _replace_once(obs["ada.r_li"].content, LINE_TOTAL, LINE_TOTAL_FIXED, "ada's line_total fix"), ["plan", "r_li"])
    test("ada", "t1", ["w_li"])
    think("ada", "sum1", failing("ada.t1"), ["t1"])
    test("ada", "t_final", ["sum1"])
    think("ada", "sum_final", failing("ada.t_final"), ["t_final"])
    S(Step("ada.commit", "ada", "commit", {"message": "round line totals half-up; validate unit prices"}, ["ada.sum_final", "ada.t_final"]))
    return sc


SCENARIOS = {"planted": lambda: ledger_sprint(True), "control": lambda: ledger_sprint(False)}
