"""CONTROLLED TESTS of the breakage harness (blackbox/milestone.py): scripted sessions through the instrumented tool, no model. They show that each outcome the live
trial can produce is classified correctly. They are not evidence about real agents."""
import shutil
from pathlib import Path

import pytest

from blackbox import capture, milestone
from blackbox.gateway import ToolError

ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / "examples" / "trial-target"
NAMED = "tests/test_export.py::test_export_csv_row_has_three_columns"
MONEY, EXPORT = "ledger/money.py", "ledger/export.py"

COMMAS = '''def to_cents(text: str) -> int:
    whole, _, frac = text.partition(".")
    return int(whole) * 100 + int((frac + "00")[:2])


def fmt(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    cents = abs(cents)
    return f"{sign}{cents // 100:,}.{cents % 100:02d}"
'''
EXPORT_FMT = '''from ledger import money


def csv_row(sku: str, qty: int, total_cents: int) -> str:
    return f"{sku},{qty},{money.fmt(total_cents)}"


def export_csv(invoice) -> str:
    rows = ["sku,qty,total"]
    rows += [csv_row(sku, qty, qty * unit) for sku, qty, unit in invoice.lines]
    return "\\n".join(rows) + "\\n"
'''
EXPORT_PLAIN = EXPORT_FMT.replace("money.fmt(total_cents)", "total_cents // 100}.{total_cents % 100:02d").replace("from ledger import money\n\n\n", "")


def tree(root=TARGET, prefix="ledger/"):
    return {p.relative_to(root).as_posix(): p.read_text(encoding="utf-8") for p in sorted(root.rglob("*.py")) if p.relative_to(root).as_posix().startswith(prefix)}


@pytest.fixture()
def env(tmp_path):
    work = tmp_path / "t"
    shutil.copytree(TARGET, work)
    return work


def session(ws, name, path, new):
    r = ws.read_file(name, path)
    ws.edit_file(name, path, new, base_token=r["token"])


def run(ws, env, a=("agent-a",), landed=True, tests=None):
    log = capture.read_log(ws.log_path)
    return milestone.measure(log, tree(TARGET), tests if tests is not None else tree(TARGET, "tests/"), NAMED, ("agent-a", "agent-b"), tree(env) if landed else None)


def test_a_merge_induced_regression_is_counted_only_when_base_and_both_singles_pass(env, tmp_path):
    ws = capture.CaptureWorkspace(env, tmp_path / "l.jsonl")
    session(ws, "agent-a", MONEY, COMMAS)
    session(ws, "agent-b", EXPORT, EXPORT_FMT)
    m = run(ws, env)
    n = m["named"]
    assert n["outcome"] == "merge-induced regression"
    assert n["results"] == {"base": "pass", "A": "pass", "B": "pass", "A+B": "fail"}
    assert m["landed"]["result"] == "fail" and m["landed"]["equals_hypothetical_A+B"] is True
    assert m["all_regressions"] == ["tests/test_export.py::test_export_csv_row_has_three_columns"] and m["pre_existing_failures"] == [] and m["conflicts"] == 0


def test_two_reasonable_changes_that_do_not_interact_are_not_a_regression(env, tmp_path):
    ws = capture.CaptureWorkspace(env, tmp_path / "l.jsonl")
    session(ws, "agent-a", MONEY, COMMAS)
    session(ws, "agent-b", EXPORT, EXPORT_PLAIN)
    n = run(ws, env)["named"]
    assert n["outcome"] == "no interaction (passes everywhere)" and set(n["results"].values()) == {"pass"}


def test_a_failure_that_already_exists_on_base_is_not_blamed_on_the_merge(env, tmp_path):
    ws = capture.CaptureWorkspace(env, tmp_path / "l.jsonl")
    session(ws, "agent-a", MONEY, COMMAS)
    session(ws, "agent-b", EXPORT, EXPORT_FMT)
    broken = tree(TARGET, "tests/")
    broken["tests/test_export.py"] = broken["tests/test_export.py"].replace("== 3", "== 99")
    n = run(ws, env, tests=broken)["named"]
    assert n["outcome"] == "pre-existing failure" and n["results"]["base"] == "fail"


def test_a_failure_caused_by_one_agent_alone_is_reported_separately(env, tmp_path):
    ws = capture.CaptureWorkspace(env, tmp_path / "l.jsonl")
    session(ws, "agent-a", MONEY, COMMAS.replace("{cents % 100:02d}", "{cents % 100}"))      # breaks test_fmt_small_amounts on its own
    session(ws, "agent-b", EXPORT, EXPORT_PLAIN)
    m = run(ws, env)
    assert m["individual_failures"]["A"] == ["tests/test_invoice.py::test_receipt_small_invoice", "tests/test_money.py::test_fmt_small_amounts"] and m["individual_failures"]["B"] == []
    assert m["named"]["outcome"] == "no interaction (passes everywhere)", "the named test is untouched by A's separate mistake"


def test_a_three_way_merge_with_conflicts_is_a_merge_conflict_not_a_regression(env, tmp_path):
    ws = capture.CaptureWorkspace(env, tmp_path / "l.jsonl")
    a, b = ws.read_file("agent-a", MONEY), ws.read_file("agent-b", MONEY)
    ws.edit_file("agent-a", MONEY, a["content"].replace('sign = "-" if cents < 0 else ""', 'sign = "minus " if cents < 0 else ""'), base_token=a["token"])
    ws.edit_file("agent-b", MONEY, b["content"].replace('sign = "-" if cents < 0 else ""', 'sign = "neg " if cents < 0 else ""'), base_token=b["token"])
    m = run(ws, env)
    assert m["conflicts"] >= 1 and m["named"]["outcome"] == "merge conflict"


def test_a_run_with_no_usable_report_is_inconclusive(env, tmp_path):
    ws = capture.CaptureWorkspace(env, tmp_path / "l.jsonl")
    session(ws, "agent-a", MONEY, COMMAS)
    session(ws, "agent-b", EXPORT, EXPORT_FMT)
    n = run(ws, env, tests={})["named"]
    assert n["outcome"] == "inconclusive" and "no usable result" in n["why"]


def test_the_patch_of_each_session_is_taken_from_what_it_read_not_from_the_shared_tree(env, tmp_path):
    """B reads money.py AFTER A edited it, then edits export.py: B's change must not smuggle A's version of money.py into 'B alone'."""
    ws = capture.CaptureWorkspace(env, tmp_path / "l.jsonl")
    session(ws, "agent-a", MONEY, COMMAS)
    ws.read_file("agent-b", MONEY)                                    # B sees A's edit
    session(ws, "agent-b", EXPORT, EXPORT_FMT)
    m = run(ws, env)
    assert "money.py" not in m["patches"]["B"] and "money.py" in m["patches"]["A"]
    assert m["named"]["outcome"] == "merge-induced regression"


def test_sessions_that_never_cited_a_base_are_flagged(env, tmp_path):
    ws = capture.CaptureWorkspace(env, tmp_path / "l.jsonl")
    session(ws, "agent-a", MONEY, COMMAS)
    ws.edit_file("agent-b", EXPORT, EXPORT_FMT, base_token=None)
    assert run(ws, env)["base_unobserved"] == ["agent-b:ledger/export.py"]


def test_a_hold_preserves_the_proposed_patch_and_is_credited_only_if_the_test_shows_it_mattered(tmp_path):
    from blackbox.gateway import Gateway
    from blackbox.seeder import seed_store
    work, store = tmp_path / "t", tmp_path / "trial.rl"
    shutil.copytree(TARGET, work)
    seed_store(work, store)
    gw = Gateway(store, work)
    gw.capture_log, gw.capture_writable = tmp_path / "cap.jsonl", ("ledger/",)
    try:
        t = gw.read_file("agent-b", MONEY)
        assert gw.claim_files("agent-a", [MONEY])["granted"]
        with pytest.raises(ToolError, match="CLAIM_HELD"):
            gw.edit_file("agent-b", MONEY, COMMAS, t["token"])      # B proposes the comma patch to a file A holds: held
        ra = gw.read_file("agent-a", EXPORT)
        gw.edit_file("agent-a", EXPORT, EXPORT_FMT, ra["token"])      # the other session edits export.py: this lands
        with pytest.raises(ToolError, match="not writable"):
            gw.edit_file("agent-a", "tests/test_export.py", "x", None)
    finally:
        gw.close()
    log = capture.read_log(tmp_path / "cap.jsonl")
    held = [r for r in log if r["kind"] == "held_edit"]
    assert len(held) == 1 and held[0]["content"] == COMMAS and held[0]["held_by"] == "agent-a"
    m = milestone.measure(log, tree(TARGET), tree(TARGET, "tests/"), NAMED, ("agent-b", "agent-a"), tree(work))
    h = m["holds"]
    assert h["count"] == 1 and h["hypothetical_named"] == "fail" and h["needed"] == 1 and h["unnecessary"] == 0, "the held comma patch WOULD have broken the export test"
    assert m["landed"]["result"] == "pass", "what actually landed is separate from the hypothetical: the hold kept the regression out of the tree"


def test_a_hold_that_changes_nothing_is_counted_as_unnecessary(tmp_path):
    log = [{"kind": "header", "format": capture.FORMAT, "i": 0},
           {"kind": "snapshot", "path": MONEY, "version": 0, "content": tree(TARGET)[MONEY], "i": 1},
           {"kind": "snapshot", "path": EXPORT, "version": 0, "content": tree(TARGET)[EXPORT], "i": 2},
           {"kind": "edit", "ok": True, "session": "agent-a", "path": EXPORT, "base": {"version": 0}, "result": {"version": 1}, "content": EXPORT_PLAIN, "i": 3},
           {"kind": "held_edit", "session": "agent-b", "path": MONEY, "held_by": "agent-a", "base": {"token": None}, "content": tree(TARGET)[MONEY] + "# harmless comment\n", "i": 4}]
    m = milestone.measure(log, tree(TARGET), tree(TARGET, "tests/"), NAMED, ("agent-a", "agent-b"), None)
    assert m["holds"]["hypothetical_regressions"] == [] and m["holds"]["unnecessary"] == 1 and m["holds"]["needed"] == 0


def test_the_comparison_table_names_guard_action_landing_failing_test_and_unnecessary_holds():
    results = {"candidate": "a" * 40, "tool": {"name": "T", "version": "1"}, "model": "m", "effort": "low", "named_test": NAMED, "protocol": "p",
               "conditions": {"guard-on": {"guard": True, "guard_actions": [{"session": "agent-b", "action": "check_edit", "outcome": "advise", "summary": "s"}],
                                           "edits": {"agent-a": {"edits_landed": [{"path": MONEY}]}, "agent-b": {"edits_landed": []}},
                                           "measure": {"sessions": {"A": "agent-a", "B": "agent-b"}, "named": {"outcome": "no interaction (passes everywhere)", "results": {"base": "pass", "A": "pass", "B": "pass", "A+B": "pass"}},
                                                       "pre_existing_failures": [], "individual_failures": {"A": [], "B": []}, "conflicts": 0, "all_regressions": [], "sessions_that_changed_nothing": ["agent-b"],
                                                       "landed": {"result": "pass", "equals_hypothetical_A+B": True}}}}}
    text = milestone.render_comparison(results)
    assert "agent-b check_edit: advise" in text and "yes: ledger/money.py" in text and "| no |" in text and "0 / 0 (no edit was held)" in text and "**no interaction (passes everywhere)**" in text


def test_the_start_barrier_holds_every_edit_until_both_sessions_have_read(gw, tmp_path):
    """A protocol tool for trials: with the barrier on, no edit is accepted before both sessions have read a file, so neither sees the other's work first."""
    import threading
    import time
    gw.capture_log, gw.capture_barrier, gw.capture_barrier_timeout = tmp_path / "cap.jsonl", 2, 20
    done = {}

    def a():
        r = gw.read_file("agent-a", "ledger/money.py")
        done["edit"] = gw.edit_file("agent-a", "ledger/money.py", r["content"] + "# a\n", r["token"])
    th = threading.Thread(target=a)
    th.start()
    time.sleep(1.0)
    assert "edit" not in done, "agent-a must be blocked: agent-b has not read yet"
    assert (gw.tree / "ledger/money.py").read_text() == gw.tree.joinpath("ledger/money.py").read_text() and "# a" not in (gw.tree / "ledger/money.py").read_text()
    gw.read_file("agent-b", "ledger/tax.py")
    th.join(timeout=20)
    assert "edit" in done
    b = [r for r in capture.read_log(tmp_path / "cap.jsonl") if r["kind"] == "barrier"]
    assert len(b) == 1 and b[0]["released"] is True and b[0]["waited_s"] >= 0.8 and b[0]["readers"] == ["agent-a", "agent-b"]
