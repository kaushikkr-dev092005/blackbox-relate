"""Phase 3 acceptance: fork, intervene, taint, incremental replay and diff on the recorded planted run."""
import json
import shutil
from pathlib import Path

import pytest

from blackbox.store import open_store
from blackbox.trace import diff, fork, replay
from blackbox.trace.engine import Engine, ReplayLeak
from blackbox.trace.recorder import event_rows
from blackbox.trace.scenarios import SCENARIOS

REPO = Path(__file__).resolve().parents[2]
STORE = REPO / "stores" / "trace.rl"
pytestmark = pytest.mark.skipif(not STORE.exists(), reason="run: python -m blackbox record --scenario planted / control")


def make_fork(tmp_path, name, at, steps):
    path = tmp_path / "t.rl"
    if not path.exists():
        shutil.copy(STORE, path)
    conn = open_store(path)
    conn.autocommit = False
    fork.fork_run(conn, "planted", name, at)
    for s in steps:
        fork.intervene(conn, name, f"step:{s}", mark_wrong=True)
    taint = fork.taint(conn, name)
    conn.commit()
    conn.autocommit = True
    return conn, taint


@pytest.fixture()
def conn(tmp_path):
    shutil.copy(STORE, tmp_path / "t.rl")
    c = open_store(tmp_path / "t.rl")
    yield c
    c.close()


def sig(engine):
    return [(e.ekey, e.payload_hash, tuple(e.parents)) for e in engine.events]


# ---------------------------------------------------------------- fork
def test_fork_copies_the_whole_run_and_records_lineage(conn):
    conn.autocommit = False
    fork.fork_run(conn, "planted", "f", 37)
    conn.commit()
    conn.autocommit = True
    n = lambda q: conn.execute(q).single()["n"]  # noqa: E731
    for label in ("Event", "FileVersion", "File", "Test"):
        assert n(f"MATCH (x:{label} {{run: 'f'}}) RETURN count(x) AS n") == n(f"MATCH (x:{label} {{run: 'planted'}}) RETURN count(x) AS n"), label
    assert n("MATCH (:Event {run: 'f'})-[d:DERIVED_FROM]->() RETURN count(d) AS n") == 238
    assert n("MATCH (:Event {run: 'f', frozen: true}) RETURN count(*) AS n") == 37
    row = conn.execute("MATCH (f:Run {id: 'f'})-[r:FORKED_FROM]->(p:Run) RETURN p.id AS parent, r.at_seq AS at").single().data()
    assert row == {"parent": "planted", "at": 37}


def test_fork_refuses_a_duplicate_name_and_a_bad_fork_point(conn):
    conn.autocommit = False
    fork.fork_run(conn, "planted", "f", 10)
    with pytest.raises(ValueError):
        fork.fork_run(conn, "planted", "f", 10)
    with pytest.raises(ValueError):
        fork.fork_run(conn, "planted", "g", 999)
    conn.rollback()


def test_intervention_before_the_fork_point_is_refused(conn):
    conn.autocommit = False
    fork.fork_run(conn, "planted", "f", 100)
    with pytest.raises(ValueError, match="frozen"):
        fork.intervene(conn, "f", "step:ada.r_li", mark_wrong=True)
    with pytest.raises(ValueError, match="not a fork"):
        fork.intervene(conn, "planted", "step:ada.r_li", mark_wrong=True)
    conn.rollback()


# ---------------------------------------------------------------- taint
def test_taint_is_the_descendant_cone_of_the_intervention(tmp_path):
    c, t = make_fork(tmp_path, "race", 37, ["ada.r_li"])
    assert (t["tainted_events"], t["untouched_events"], t["total_events"]) == (18, 132, 150)
    assert t["by_agent"] == {"ada": 18}
    assert set(t["tainted_steps"]) == {"ada.r_li", "ada.plan", "ada.w_li", "ada.t1", "ada.sum1", "ada.t_final", "ada.sum_final", "ada.commit"}
    c.close()


def test_taint_of_two_interventions_is_the_union(tmp_path):
    c, both = make_fork(tmp_path, "both", 20, ["ada.r_li", "cy.plan"])
    assert both["tainted_events"] == 85 and set(both["by_agent"]) == {"ada", "ben", "cy"}
    c.close()


def test_taint_does_not_reach_events_that_do_not_depend_on_the_intervention(tmp_path):
    c, t = make_fork(tmp_path, "race", 37, ["ada.r_li"])
    untouched = {r["step"] for r in (x.data() for x in c.execute("MATCH (e:Event {run: 'race', tainted: false}) RETURN DISTINCT e.step AS step").fetchall())}
    assert not any(s.startswith(("ben.", "cy.")) is False and s in untouched and s.startswith("ada.r_li") for s in untouched)
    assert "cy.loop3_t" in untouched and "ben.w_pay" in untouched
    c.close()


# ---------------------------------------------------------------- replay: the controls
def test_recorded_executor_reexecutes_nothing_and_reproduces_the_chain(tmp_path):
    c, _ = make_fork(tmp_path, "ctl", 0, ["ada.start"])
    r = replay.replay(c, SCENARIOS["planted"](), "ctl", "recorded")
    assert (r.reexecuted_events, r.reused_events, r.inserted_events) == (0, 150, 0)
    assert event_rows("planted", r.engine)[1] == c.execute("MATCH (r:Run {id: 'planted'}) RETURN r.head_hash AS h").single()["h"]
    c.close()


def test_live_executor_fails_loudly_instead_of_pretending(tmp_path):
    c, _ = make_fork(tmp_path, "ctl", 0, ["ada.start"])
    with pytest.raises(NotImplementedError, match="not implemented"):
        replay.replay(c, SCENARIOS["planted"](), "ctl", "live")
    c.close()


# ---------------------------------------------------------------- replay: the interventions, against ground truth
@pytest.mark.parametrize("name, at, steps, pct, final_failures", [
    ("race", 37, ["ada.r_li"], 12.0, 4),
    ("halluc", 20, ["cy.plan"], 52.0, 1),
    ("both", 20, ["ada.r_li", "cy.plan"], 55.3, 0),
])
def test_incremental_replay_equals_full_re_execution(tmp_path, name, at, steps, pct, final_failures):
    c, _ = make_fork(tmp_path, name, at, steps)
    inc = replay.replay(c, SCENARIOS["planted"](), name, "scripted")
    truth = Engine(SCENARIOS["planted"](), tainted=None, wrong=set(steps))   # execute EVERYTHING live, no reuse
    truth.run()
    assert sig(inc.engine) == sig(truth), "incremental replay must be identical to re-executing the whole scenario"
    assert inc.reexecuted_pct == pytest.approx(pct, abs=0.1)
    last = json.loads([e for e in inc.engine.events if e.kind == "test_run"][-1].payload)["failed"]
    assert len(last) == final_failures
    assert inc.reexecuted_events + inc.reused_events + inc.removed_events == 150
    c.close()


def test_one_intervention_flips_a_failing_test_to_passing(tmp_path):
    c, _ = make_fork(tmp_path, "race", 37, ["ada.r_li"])
    r = replay.replay(c, SCENARIOS["planted"](), "race", "scripted")
    c.autocommit = False
    replay.commit_replay(c, r, "race", "race-replay", "planted", 37)
    c.commit()
    c.autocommit = True
    flips = diff.diff(c, "planted", "race-replay")["test_flips"]
    assert flips == [{"test": "tests/test_unit_price_validation.py::test_negative_unit_price_is_rejected", "before": "fail", "after": "pass"}]
    c.close()


def test_both_interventions_turn_the_whole_run_green_and_diff_says_exactly_what_changed(tmp_path):
    c, _ = make_fork(tmp_path, "both", 20, ["ada.r_li", "cy.plan"])
    r = replay.replay(c, SCENARIOS["planted"](), "both", "scripted")
    c.autocommit = False
    replay.commit_replay(c, r, "both", "both-replay", "planted", 20)
    c.commit()
    c.autocommit = True
    d = diff.diff(c, "planted", "both-replay")
    assert len(d["test_flips"]) == 5 and all(f["before"] == "fail" and f["after"] == "pass" for f in d["test_flips"])
    assert [v["path"] for v in d["final_versions_differ"]] == ["ledger/lineitem.py", "ledger/payments.py", "ledger/report.py"]
    assert len(d["removed_events"]) == 2 and len(d["added_events"]) == 3
    assert d["unchanged_events"] + len(d["changed_events"]) + len(d["removed_events"]) == 150
    assert d["b_stats"]["pct"] == pytest.approx(55.3, abs=0.1) and d["b_stats"]["reused"] == 65
    c.close()


def test_diff_of_a_run_with_itself_is_empty(conn):
    d = diff.diff(conn, "planted", "planted")
    assert not d["changed_events"] and not d["removed_events"] and not d["added_events"] and not d["test_flips"]
    assert d["unchanged_events"] == 150


# ---------------------------------------------------------------- replay doubles as a completeness test of the graph
def test_replay_catches_a_missing_causal_edge(tmp_path):
    """The safety net behind "reuse is safe". Taint the changed write but not the test run that follows it, as if the graph were
    missing that edge: the reused test-run event would have different inputs, and replay must raise instead of reusing it."""
    c, _ = make_fork(tmp_path, "race", 37, ["ada.r_li"])
    recorded = replay.load_recorded(c, "race")
    too_little = {"ada.r_li", "ada.plan", "ada.w_li"}            # the real cone also contains ada.t1, ada.sum1, ...
    with pytest.raises(ReplayLeak, match="ada.t1"):
        Engine(SCENARIOS["planted"](), recorded=recorded, tainted=too_little, wrong={"ada.r_li"}).run()
    # and with the complete cone the same replay is clean
    full = {"ada.r_li", "ada.plan", "ada.w_li", "ada.t1", "ada.sum1", "ada.t_final", "ada.sum_final", "ada.commit"}
    Engine(SCENARIOS["planted"](), recorded=recorded, tainted=full, wrong={"ada.r_li"}).run()
    c.close()
