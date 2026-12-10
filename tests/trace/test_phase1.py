"""Phase 1 acceptance: the recorded run, its graph, and the rules that create each causal edge."""
import json
from collections import Counter
from pathlib import Path

import pytest

from blackbox.store import open_store
from blackbox.trace.counts import run_counts
from blackbox.trace.engine import R_DATAFLOW, R_SUPERSEDES, R_VERSION, Engine
from blackbox.trace.model import GENESIS, chain_hash
from blackbox.trace.recorder import event_rows
from blackbox.trace.scenarios import SCENARIOS

REPO = Path(__file__).resolve().parents[2]
STORE = REPO / "stores" / "trace.rl"


@pytest.fixture(scope="session")
def engines():
    """Both scenarios, executed for real once per test session (each runs the real pytest several times)."""
    out = {}
    for name, make in SCENARIOS.items():
        e = Engine(make())
        e.run()
        out[name] = e
    return out


# ------------------------------------------------------------------ the run itself
def test_planted_run_is_a_multi_agent_run_of_hundreds_of_events(engines):
    e = engines["planted"]
    assert len(e.events) == 150 and {ev.agent for ev in e.events} == {"ada", "ben", "cy"}
    assert Counter(ev.kind for ev in e.events) == {"tool_call": 38, "tool_result": 38, "message": 24, "file_read": 16, "test_run": 11,
                                                   "error": 11, "file_write": 11, "commit": 1}
    touched = Counter(ev.name for ev in e.events if ev.kind == "file_write")
    assert touched["ledger/lineitem.py"] == 2 and touched["ledger/report.py"] == 6  # overlapping files


def test_control_run_is_clean(engines):
    e = engines["control"]
    last = [ev for ev in e.events if ev.kind == "test_run"][-1]
    assert last.status == "pass" and json.loads(last.payload)["failed"] == {}
    assert [ev for ev in e.events if ev.kind == "commit"][-1].status == "ok"


def test_planted_failure_modes_are_real_consequences_of_real_files(engines):
    e = engines["planted"]
    v = {x.id: x for x in e.all_versions}
    # 1. stale-read race: ada's lineitem.py@v2 was built from v0 and does not contain ben's v1 validation
    assert "require_non_negative" in v["ledger/lineitem.py@v1"].content
    assert "require_non_negative" not in v["ledger/lineitem.py@v2"].content and "round_half_up(" in v["ledger/lineitem.py@v2"].content
    # 2. hallucinated API: the helper does not exist, the call appears in two files, and the tests say so
    assert "def round_half_up_cents" not in e.sc.base["ledger/money.py"]
    assert "round_half_up_cents" in v["ledger/report.py@v1"].content and "round_half_up_cents" in v["ledger/payments.py@v1"].content
    final = json.loads([ev for ev in e.events if ev.kind == "test_run"][-1].payload)["failed"]
    assert any("no attribute 'round_half_up_cents'" in m for m in final.values())
    assert any("DID NOT RAISE" in m for m in final.values())          # the clobbered validation
    # 3. doom loop: the same failing call and the same failing result, five times
    attempts = Counter(ev.extra["attempt"] for ev in e.events if ev.kind == "error" and ev.agent == "cy")
    assert max(attempts.values()) >= 5


def test_recording_is_deterministic_so_the_chain_can_be_pinned(engines):
    again = Engine(SCENARIOS["control"]())
    again.run()
    assert event_rows("control", again)[1] == event_rows("control", engines["control"])[1]


# ------------------------------------------------------------------ the causal rules
def test_every_edge_points_to_an_earlier_event_so_the_graph_is_acyclic(engines):
    for e in engines.values():
        assert all(p < ev.seq for ev in e.events for p, _ in ev.parents)


def test_only_the_first_events_of_each_agent_are_roots(engines):
    e = engines["planted"]
    roots = [ev for ev in e.events if not ev.parents]
    assert {ev.step for ev in roots} == {"ada.start", "ben.start", "cy.start"}


def test_a_read_of_a_written_version_derives_from_the_write_that_produced_it(engines):
    e = engines["planted"]
    reads = [ev for ev in e.events if ev.kind == "file_read" and ev.reads and e.versions and any(
        v.id == ev.reads[0] and v.writer_seq for v in e.all_versions)]
    assert reads, "the planted run must contain a read of a freshly written version"
    by_id = {v.id: v for v in e.all_versions}
    for ev in reads:
        writer = by_id[ev.reads[0]].writer_seq
        assert (writer, R_VERSION) in ev.parents


def test_a_write_over_an_existing_version_records_the_overwrite(engines):
    e = engines["planted"]
    by_id = {v.id: v for v in e.all_versions}
    for ev in e.events:
        if ev.kind == "file_write" and by_id[ev.wrote].supersedes and by_id[by_id[ev.wrote].supersedes].writer_seq:
            assert (by_id[by_id[ev.wrote].supersedes].writer_seq, R_SUPERSEDES) in ev.parents


def test_writes_derive_from_the_reads_they_were_computed_from(engines):
    e = engines["planted"]
    ada_w = next(ev for ev in e.events if ev.step == "ada.w_li" and ev.kind == "file_write")
    ada_r = next(ev for ev in e.events if ev.step == "ada.r_li" and ev.kind == "tool_result")
    assert (ada_r.seq, R_DATAFLOW) in ada_w.parents


def test_hash_chain_links_every_event_to_its_predecessor(engines):
    rows, head = event_rows("planted", engines["planted"])
    prev = GENESIS
    for r in rows:
        assert r["prev_hash"] == prev
        assert r["hash"] == chain_hash({**r, "parents": [p for p, _ in r["parents"]]}, prev)
        prev = r["hash"]
    assert prev == head


# ------------------------------------------------------------------ the committed store (Cypher)
pytestmark_store = pytest.mark.skipif(not STORE.exists(), reason="run: python -m blackbox record --scenario planted && ... control")

EXPECTED = {
    "planted": {"nodes": {"Event": 150, "File": 12, "FileVersion": 22, "Run": 1, "Test": 42, "Agent": 3, "Loop": 1, "Assessment": 10},
                "edges": {"NEXT": 149, "DERIVED_FROM": 238, "TRIGGERED": 460, "READ": 16, "WROTE": 11, "HAS_EVENT": 150,
                          "PERFORMED": 150, "HAS_VERSION": 22, "SUPERSEDES": 10, "STALE_READ": 1, "CLOBBERED": 1, "ASSESSED": 10},
                "derived_by_rule": {"call": 38, "consumes": 85, "dataflow": 12, "result": 49, "supersedes": 6, "version": 1, "workspace": 47}},
    "control": {"nodes": {"Event": 103, "File": 12, "FileVersion": 17, "Run": 1, "Test": 42, "Agent": 3, "Assessment": 5},
                "edges": {"NEXT": 102, "DERIVED_FROM": 154, "TRIGGERED": 250, "READ": 16, "WROTE": 6, "HAS_EVENT": 103,
                          "PERFORMED": 103, "HAS_VERSION": 17, "SUPERSEDES": 5, "ASSESSED": 5},
                "derived_by_rule": {"call": 28, "consumes": 57, "dataflow": 7, "result": 32, "supersedes": 1, "version": 2, "workspace": 27}},
}


@pytestmark_store
@pytest.mark.parametrize("run", ["planted", "control"])
def test_committed_store_has_the_expected_counts_per_node_and_edge_type(run):
    conn = open_store(STORE, read_only=True)
    try:
        assert run_counts(conn, run) == EXPECTED[run]
    finally:
        conn.close()


@pytestmark_store
def test_committed_store_matches_a_fresh_execution_of_the_scenarios(engines):
    """The committed `.rl` is reproducible: re-running the scenarios gives the same chain head."""
    conn = open_store(STORE, read_only=True)
    try:
        heads = {r["id"]: r["head"] for r in (x.data() for x in conn.execute("MATCH (r:Run) RETURN r.id AS id, r.head_hash AS head").fetchall())}
    finally:
        conn.close()
    assert heads["planted"] == event_rows("planted", engines["planted"])[1]
    assert heads["control"] == event_rows("control", engines["control"])[1]