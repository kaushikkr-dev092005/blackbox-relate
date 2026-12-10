"""The four choices of the incident view, asserted against the store (never against a table in the UI), the replay accounting,
the reproduce command, and the incremental-versus-from-scratch equivalence with its negative checks."""
import json
import shutil
from pathlib import Path

import pytest

from blackbox.cli import main
from blackbox.store import open_store
from blackbox.trace import diff, fork, fullrerun, incident, reproduce

ROOT = Path(__file__).resolve().parents[2]
STORE = ROOT / "stores" / "trace.rl"
CH = {c["id"]: c for c in incident.CHOICES}


@pytest.fixture(scope="module")
def conn():
    c = open_store(STORE, read_only=True)
    yield c
    c.close()


FLIPPED = ["tests/test_payments.py::test_installments_sum_to_total", "tests/test_report.py::test_render_report_lists_totals",
           "tests/test_report.py::test_revenue_summary_counts_invoices", "tests/test_report.py::test_revenue_summary_subtotal_with_half_cent_invoice"]
NEG = "tests/test_unit_price_validation.py::test_negative_unit_price_is_rejected"


def test_original_recording_has_five_failures_out_of_42_and_the_planted_edits(conn):
    s = incident.summarise(conn, CH["original"])
    assert (s["failures"], s["tests"]) == (5, 42) and sorted(s["failing"]) == sorted(FLIPPED + [NEG])
    loss = incident.rows(conn, incident.LOSS_VERSIONS, run="planted")
    assert [(r["write_seq"], r["lost_event"], r["path"], r["end_state"]) for r in loss] == [(138, 57, "ledger/lineitem.py", "still missing")]
    assert incident.rows(conn, hazards_stale(), run="planted")[0]["read_seq"] == 39


def hazards_stale():
    return incident.QUERIES["stale_reads"]


def test_refresh_adas_read(conn):
    s = incident.summarise(conn, CH["ada"])
    assert s["failures"] == 4 and [f["test"] for f in s["flips"]] == [NEG]
    c = s["counts"]
    assert (c["rerun"], c["original"], c["reused"], c["removed"], c["inserted"], c["replay"]) == (18, 150, 132, 0, 3, 153)


def test_correct_cys_helper_call(conn):
    s = incident.summarise(conn, CH["cy"])
    assert s["failures"] == 1 and s["failing"] == [NEG]
    assert sorted(f["test"] for f in s["flips"]) == FLIPPED
    c = s["counts"]
    assert (c["rerun"], c["original"], c["reused"], c["removed"], c["inserted"], c["replay"]) == (78, 150, 72, 0, 0, 150)


def test_apply_both_corrections(conn):
    s = incident.summarise(conn, CH["both"])
    assert s["failures"] == 0 and sorted(f["test"] for f in s["flips"]) == sorted(FLIPPED + [NEG])
    c = s["counts"]
    assert (c["rerun"], c["original"], c["reused"], c["removed"], c["inserted"], c["replay"]) == (83, 150, 65, 2, 3, 151)


def test_counts_that_do_not_add_up_are_refused():
    ok = {"original": 150, "rerun": 83, "reused": 65, "removed": 2, "inserted": 3, "replay": 151}
    assert incident.check_counts(dict(ok)) == ok
    with pytest.raises(ValueError, match="accounting"):
        incident.check_counts({**ok, "removed": 1})          # 83 + 65 + 1 != 150
    with pytest.raises(ValueError, match="accounting"):
        incident.check_counts({**ok, "replay": 150})         # 83 + 65 + 3 != 150


def test_diff_uses_the_original_count_for_the_percentage_and_separates_output_changes(conn, capsys):
    d = diff.diff(conn, "planted", "fix-both-replay")
    assert d["accounting"] == {"original": 150, "rerun": 83, "reused": 65, "removed": 2, "inserted": 3, "replay": 151, "rerun_pct": 55.3}
    text = diff.render(d)
    assert "83 re-executed (55.3%)" in text and "of the 148" not in text and "148" not in text
    assert "The replay has 151 events (83 + 65 + 3)" in text
    # a different question, shown on its own line: how many recorded outputs changed
    assert "Recorded outputs (a different question from cost" in text and "86 identical, 62 changed, 2 removed, 3 added" in text
    assert d["accounting"]["rerun"] != d["unchanged_events"]
    assert main(["diff", "planted", "fix-both-replay"]) == 0
    assert "83 re-executed (55.3%)" in capsys.readouterr().out


def test_diff_of_a_non_replay_has_no_accounting(conn):
    assert diff.diff(conn, "planted", "control")["accounting"] is None


def test_rendered_reproduce_text_for_every_choice_matches_the_store(tmp_path, capsys):
    """Through the real entry point: python -m blackbox reproduce <choice> in a temporary store."""
    want = {"original": (5, None), "ada": (4, (18, 132, 0, 3, 153)), "cy": (1, (78, 72, 0, 0, 150)), "both": (0, (83, 65, 2, 3, 151))}
    for cid, (failing, counts) in want.items():
        assert main(["reproduce", cid]) == 0, cid
        out = capsys.readouterr().out
        assert f"final test run: {failing} failing of 42" in out and "same result as the committed fixture: yes" in out
        assert "recorded history intact (hash chain): yes" in out and "temporary store" in out
        if counts:
            r, u, rm, ins, total = counts
            assert f"re-executed {r} of the 150 original events" in out and f"reused {u}, {rm} no longer occur, {ins} inserted; the replay has {total} events" in out


def test_reproduce_handles_name_collisions_and_retries_in_a_store_that_already_has_the_forks(tmp_path):
    store = tmp_path / "copy.rl"
    shutil.copy(STORE, store)
    first = reproduce.reproduce("ada", store)
    assert first["names"] == ["fix-race-2", "fix-race-2-replay"] and first["matches_committed"] is True
    # an interrupted earlier attempt: a fork exists but its replay was never written
    c = open_store(store)
    c.autocommit = False
    fork.fork_run(c, "planted", "fix-race-3", 37)
    c.commit()
    c.close()
    again = reproduce.reproduce("ada", store)
    assert again["names"] == ["fix-race-4", "fix-race-4-replay"] and again["failing"] == first["failing"]
    c = open_store(store, read_only=True)
    try:
        assert c.execute("MATCH (r:Run) WHERE r.id STARTS WITH 'fix-race' RETURN count(r) AS n").single()["n"] == 7   # 2 committed, 2 from the first attempt, 1 stranded fork, 2 from the retry
    finally:
        c.close()


def test_reproduce_rejects_an_unknown_choice():
    with pytest.raises(ValueError, match="unknown choice"):
        reproduce.reproduce("nobody")


@pytest.mark.parametrize("cid", ["ada", "cy", "both"])
def test_incremental_replay_equals_a_from_scratch_run(conn, cid):
    r = fullrerun.compare(conn, CH[cid])
    assert r["equal"] is True and r["leak"] is None
    assert all(r[k] for k in ("same_event_keys", "same_payload_hashes", "same_parent_edges", "same_final_files", "same_test_outcomes"))
    assert r["tests_compared"] == 42 and r["files_compared"] == 12
    assert r["executed_from_scratch"] == r["events"] and r["executed_incrementally"] < r["executed_from_scratch"]


def test_understating_the_affected_steps_is_caught_both_ways(conn):
    """The comparison can fail. Leave out a step downstream of the change and the reuse guard raises; leave out the step that applies
    the intervention and the replay finishes but disagrees with the from-scratch run."""
    leak = fullrerun.compare(conn, CH["ada"], understate=["ada.t1"])
    assert leak["equal"] is False and "ada.t1" in leak["leak"] and "untainted event has different inputs" in leak["leak"]
    wrong = fullrerun.compare(conn, CH["ada"], understate=["ada.w_li"])
    assert wrong["equal"] is False and wrong["leak"] is None and not wrong["same_final_files"] and not wrong["same_test_outcomes"]


def test_reproduce_full_through_the_cli(capsys):
    assert main(["reproduce", "ada", "--full"]) == 0
    out = capsys.readouterr().out
    assert "full rerun from scratch (153 events executed, against 21 incrementally)" in out and "DIFFERENT" not in out


def test_viewer_incident_data_is_the_python_definition_without_outcomes():
    doc = json.loads((ROOT / "viewer" / "data" / "incident.json").read_text(encoding="utf-8"))
    assert doc["choices"] == incident.CHOICES and doc["queries"] == incident.QUERIES and doc["controls"] == incident.CONTROLS
    assert {c["choice"] for c in doc["full_rerun"]} == {"ada", "cy", "both"} and all(c["equal"] for c in doc["full_rerun"])
    flat = json.dumps(doc["choices"])
    for banned in ("failures", "flips", "reused", "55.3"):
        assert banned not in flat, "an outcome leaked into the choice definitions"
