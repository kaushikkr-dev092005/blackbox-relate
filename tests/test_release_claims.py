"""Every number a judge reads is checked against the evidence it comes from, and the judge-facing documents cannot drift away from it.

Two experiments are kept apart: the 42-test incident replay (scripted agents, `stores/trace.rl`) and the six-test live trial (four real Claude Code sessions, `evals/milestone/live-trial-ab99723`).
"""
import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from blackbox.store import open_store

ROOT = Path(__file__).resolve().parents[1]
NEG = "tests/test_unit_price_validation.py::test_negative_unit_price_is_rejected"
LIVE = ROOT / "evals" / "milestone" / "live-trial-ab99723"
DOCS = ["README.md", "docs/README.md.in", "docs/SUBMISSION.md", "docs/MILESTONE.md", "docs/DEMO_SCRIPT.md", "docs/COORDINATION.md", "docs/FEATURE_MATRIX.md", "docs/CAPTURE.md", "docs/EVALUATIONS.md"]


def text(p: str) -> str:
    return (ROOT / p).read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def store():
    c = open_store(str(ROOT / "stores" / "trace.rl"), read_only=True)
    yield c
    c.close()


def q(c, query, **params):
    return [x.data() for x in c.execute(query, params).fetchall()]


def final_tests(c, run):
    seq = q(c, "MATCH (e:Event {run:$run,kind:'test_run'}) RETURN max(e.seq) AS seq", run=run)[0]["seq"]
    rows = q(c, "MATCH (:Event {run:$run,seq:$seq})-[r:TRIGGERED]->(t:Test) RETURN t.nodeid AS name, r.result AS outcome ORDER BY name", run=run, seq=seq)
    return len(rows), sorted(r["name"] for r in rows if r["outcome"] == "fail")


# ---------------------------------------------------------------------------------------------- the 42-test replay
def test_the_four_choices_5_4_1_0_of_42_and_the_test_that_ada_recovers(store):
    got = {name: final_tests(store, run) for name, run in [("original", "planted"), ("ada", "fix-race-replay"), ("cy", "fix-hallucination-replay"), ("both", "fix-both-replay")]}
    assert [(k, len(v[1])) for k, v in got.items()] == [("original", 5), ("ada", 4), ("cy", 1), ("both", 0)] and all(v[0] == 42 for v in got.values())
    assert sorted(set(got["original"][1]) - set(got["ada"][1])) == [NEG], "Refresh Ada recovers exactly one test"
    assert got["cy"][1] == [NEG] and got["both"][1] == []
    assert len(got["ada"][1]) == 4 and NEG not in got["ada"][1], "the four that remain are not the one Ada's overwrite broke"


def test_the_preserved_change_has_one_stale_read_and_no_clobbered_edge_and_the_true_loss_has_one(store):
    def edges(run, kind):
        return q(store, f"MATCH (a:Event {{run:$run}})-[r:{kind}]->(b:Event) RETURN count(r) AS n", run=run)[0]["n"]
    assert (edges("config-kept", "STALE_READ"), edges("config-kept", "CLOBBERED")) == (1, 0)
    assert (edges("config-lost", "STALE_READ"), edges("config-lost", "CLOBBERED")) == (1, 1)
    ev = json.loads(text("evals/milestone/store-check.json"))
    assert ev["kept_control_has_clobbered_edge"] is False and ev["rebuild_twice"]["kept_control_has_clobbered_edge_after_rebuild"] is False
    assert ev["rebuild_twice"]["edge_sets_identical_after_each_rebuild"] and ev["run_count"] == ev["pin_count"] == 11


def test_the_generated_readme_table_agrees_with_the_store():
    readme = text("README.md")
    for label, n in [("Original recording", 5), ("Refresh Ada's read", 4), ("Correct Cy's helper call", 1), ("Apply both corrections", 0)]:
        assert f"| {label} | {n} of 42 |" in readme, label
    assert NEG in readme.split("| Refresh Ada's read |")[1].split("\n")[0], "the recovered test is named in the Refresh Ada row"


# ---------------------------------------------------------------------------------------------- the six-test live trial
def test_the_verified_four_session_trial_says_what_the_documents_say():
    r = json.loads((LIVE / "results.json").read_text(encoding="utf-8"))
    assert r["candidate"].startswith("ab997239863d") and r["task_variant"] == "shared-file" and r["barrier"] is True
    ids = [s["session_id"] for c in r["conditions"].values() for s in c["sessions"].values()]
    assert len(ids) == len(set(ids)) == 4
    off, on = r["conditions"]["guard-off"]["measure"], r["conditions"]["guard-on"]["measure"]
    # six tests in every landed workspace, all passing
    for cond in ("guard-off", "guard-on"):
        suite = ET.parse(LIVE / cond / "junit" / "landed.xml").getroot().find("testsuite")
        assert (suite.get("tests"), suite.get("failures"), suite.get("errors")) == ("6", "0", "0"), cond
    # guard off: B erased A's change
    assert off["intent"]["landed"] == {"A": False, "B": True} and off["intent"]["lost_from_landed"] == ["A"]
    # guard on: B's claim held, A's change survived, B's task unfinished, no edit was held
    acts = [(a["session"], a["action"], a["outcome"]) for a in r["conditions"]["guard-on"]["guard_actions"]]
    assert ("agent-b", "claim", "held") in acts and "holds" not in on and on["intent"]["landed"] == {"A": True, "B": False} and on["sessions_that_changed_nothing"] == ["agent-b"]
    # the independent proposals conflicted before the named test ran; B supplied no on-arm patch
    assert off["conflicts"] == 1 and off["named"]["outcome"] == "merge conflict" and off["named"]["results"]["A+B"] is None
    assert r["conditions"]["guard-on"]["edits"]["agent-b"]["edits_landed"] == [] and r["conditions"]["guard-on"]["edits"]["agent-b"]["edits_held"] == []
    assert "holds" not in off and off["all_regressions"] == [] and on["all_regressions"] == []


def test_the_addendum_report_has_three_collection_errors_and_the_named_test_never_ran():
    suite = ET.parse(LIVE.parent / "live-trial-ab99723-addendum" / "guard-off.A_plus_B.independent.xml").getroot().find("testsuite")
    assert (suite.get("tests"), suite.get("errors"), suite.get("failures")) == ("3", "3", "0")
    assert not any("test_export_csv_row_has_three_columns" in (t.get("name") or "") for t in suite.iter("testcase"))


# ---------------------------------------------------------------------------------------------- the documents
def test_no_document_claims_regression_prevention_without_saying_it_is_unproven():
    ok = re.compile(r"(?i)unproven|not (shown|demonstrated|established)|did not show|no prevention|cannot be (shown|credited)|nothing to prevent|no failing")
    for doc in DOCS:
        for n, line in enumerate(text(doc).splitlines(), 1):
            if re.search(r"(?i)prevent\w*\s+(a\s+|the\s+|any\s+)?(merge-induced\s+)?regression", line):
                assert ok.search(line), f"{doc}:{n} claims prevention: {line.strip()[:160]}"


def test_unnecessary_edit_holds_are_reported_as_not_applicable_never_as_zero():
    for doc in DOCS:
        t = text(doc)
        assert "0 of 0" not in t and not re.search(r"unnecessary[^.\n]{0,40}\b0\b(?! of the)", t), doc
    for doc in ("README.md", "docs/SUBMISSION.md", "docs/MILESTONE.md"):
        assert re.search(r"(?i)unnecessary edit holds[^.\n]*N/A", text(doc)), doc


def test_the_two_experiments_are_kept_apart_in_every_judge_facing_summary():
    for doc in ("README.md", "docs/SUBMISSION.md", "docs/MILESTONE.md"):
        t = text(doc)
        assert re.search(r"six-test", t) and re.search(r"42-test", t), doc
    assert "erased agent A's change while all six tests" in text("README.md") or "erased A's change" in text("README.md")


def test_the_script_carries_the_verified_numbers_and_the_opening_line():
    t = text("docs/DEMO_SCRIPT.md")
    assert t.index("Five tests failed. How many did Ada's overwrite actually break?") < t.index("Refresh Ada") < t.index("Correct Cy") < t.index("Apply both") < t.index("Controls") < t.index("live-trial-ab99723")
    for s in ("5 of 42", "4 of 42", "1 of 42", "0 of 42", "test_negative_unit_price_is_rejected", "B's task remained unfinished", "unproven"):
        assert s in t, s


def test_the_sealed_report_is_described_as_not_well_formed_and_the_valid_rerun_is_linked():
    t = text("docs/MILESTONE.md")
    assert "not well-formed XML" in t and "three collection errors" in t and "live-trial-ab99723-addendum" in t
    assert "never ran" in t
