"""Phase 2 acceptance: hazards and blame, on tiny hand-built graphs and on the recorded runs."""
import json
import shutil
from pathlib import Path

import pytest

from blackbox.store import open_store
from blackbox.trace import blame, hazards, render

REPO = Path(__file__).resolve().parents[2]
STORE = REPO / "stores" / "trace.rl"


# ---------------------------------------------------------------- tiny hand-built graphs
CONTENT = {}


def build(conn, events, versions, edges, reads, writes, supersedes):
    """events: (seq, agent, kind, name); edges: (child_seq, parent_seq)."""
    for seq, agent, kind, name in events:
        conn.execute("CREATE (:Event {id: $id, run: 'r', seq: $s, agent: $a, kind: $k, name: $n, step: $n, payload: '', payload_hash: '', status: 'ok'})",
                     {"id": f"r:{seq}", "s": seq, "a": agent, "k": kind, "n": name})
    conn.execute("CREATE (:Run {id: 'r', kind: 'recorded'})")
    for vid, path in versions:
        # content is real text: v0 'a', v1 (bob's change) 'b', v2 (the later write) per CONTENT below
        conn.execute("CREATE (:FileVersion {id: $id, run: 'r', path: $p, version_no: $n, content: $c})",
                     {"id": vid, "p": path, "n": int(vid.rsplit("@v", 1)[1]), "c": CONTENT.get(vid, "x\n")})
    for c, p in edges:
        conn.execute("MATCH (a:Event {id: $a}), (b:Event {id: $b}) CREATE (a)-[:DERIVED_FROM {rule: 'dataflow'}]->(b)", {"a": f"r:{c}", "b": f"r:{p}"})
    for seq, vid in reads:
        conn.execute("MATCH (e:Event {id: $e}), (v:FileVersion {id: $v}) CREATE (e)-[:READ]->(v)", {"e": f"r:{seq}", "v": vid})
    for seq, vid in writes:
        conn.execute("MATCH (e:Event {id: $e}), (v:FileVersion {id: $v}) CREATE (e)-[:WROTE]->(v)", {"e": f"r:{seq}", "v": vid})
    for new, old in supersedes:
        conn.execute("MATCH (a:FileVersion {id: $a}), (b:FileVersion {id: $b}) CREATE (a)-[:SUPERSEDES]->(b)", {"a": new, "b": old})


def race_graph(fresh: bool, keeps_change: bool = False):
    """alice reads F@v0 (1), bob writes F@v1 (2), alice writes F (3) from her read. If `fresh`, alice re-reads F@v1 first.

    bob turns the line 'a' into 'b'. alice's result drops 'b' (a lost update) unless she re-read first or `keeps_change`."""
    conn = open_store(":memory:")
    CONTENT.clear()
    CONTENT.update({"F@v0": "a\n", "F@v1": "b\n", "F@v2": "b\nc\n" if (keeps_change or fresh) else "a\nc\n"})
    ev = [(1, "alice", "file_read", "F"), (2, "bob", "file_write", "F"), (3, "alice", "file_write", "F")]
    ver = [("F@v0", "F"), ("F@v1", "F"), ("F@v2", "F")]
    if fresh:
        ev = [(1, "alice", "file_read", "F"), (2, "bob", "file_write", "F"), (3, "alice", "file_read", "F"), (4, "alice", "file_write", "F")]
        build(conn, ev, ver, [(4, 3)], [(1, "F@v0"), (3, "F@v1")], [(2, "F@v1"), (4, "F@v2")], [("F@v1", "F@v0"), ("F@v2", "F@v1")])
    else:
        build(conn, ev, ver, [(3, 1)], [(1, "F@v0")], [(2, "F@v1"), (3, "F@v2")], [("F@v1", "F@v0"), ("F@v2", "F@v1")])
    return conn


def test_stale_read_is_detected_on_the_minimal_race():
    f = hazards.find(race_graph(fresh=False), "r")
    assert len(f["stale_reads"]) == 1
    s = f["stale_reads"][0]
    assert (s["read_seq"], s["overwritten_at"], s["write_seq"], s["reader"], s["other_agent"]) == (1, 2, 3, "alice", "bob")
    assert s["overwrote_it"] is True and s["severity"] == "high"
    assert (s["effect"], s["end_state"]) == ("removed", "still missing") and len(f["clobbered"]) == 1


def test_a_stale_read_that_kept_the_change_is_not_a_clobber():
    f = hazards.find(race_graph(fresh=False, keeps_change=True), "r")
    assert [(s["effect"], s["severity"]) for s in f["stale_reads"]] == [("preserved", "low")]
    assert f["clobbered"] == [] and f["coverage"]["lost"] == 0 and f["coverage"]["stale_preserved"] == 1


def test_no_stale_read_when_the_agent_re_reads_first():
    assert hazards.find(race_graph(fresh=True), "r")["stale_reads"] == []


def test_a_write_to_a_different_file_is_not_a_stale_read():
    conn = open_store(":memory:")
    build(conn, [(1, "alice", "file_read", "F"), (2, "bob", "file_write", "F"), (3, "alice", "file_write", "G")],
          [("F@v0", "F"), ("F@v1", "F"), ("G@v0", "G")], [(3, 1)], [(1, "F@v0")], [(2, "F@v1"), (3, "G@v0")], [("F@v1", "F@v0")])
    assert hazards.find(conn, "r")["stale_reads"] == []


def test_the_same_agent_overwriting_its_own_file_is_not_a_race():
    conn = open_store(":memory:")
    build(conn, [(1, "alice", "file_read", "F"), (2, "alice", "file_write", "F"), (3, "alice", "file_write", "F")],
          [("F@v0", "F"), ("F@v1", "F"), ("F@v2", "F")], [(3, 1), (2, 1)], [(1, "F@v0")], [(2, "F@v1"), (3, "F@v2")],
          [("F@v1", "F@v0"), ("F@v2", "F@v1")])
    assert hazards.find(conn, "r")["stale_reads"] == []


def test_loop_needs_the_same_failing_call_and_result_three_times():
    conn = open_store(":memory:")
    for i in range(1, 5):
        conn.execute("CREATE (:Event {id: $id, run: 'r', seq: $s, agent: 'a', kind: 'error', call_hash: 'c', payload_hash: 'e', payload: '', name: 'x', step: 'x'})",
                     {"id": f"r:{i}", "s": i})
    assert [l["n"] for l in hazards.find(conn, "r", min_loop=3)["loops"]] == [4]
    assert hazards.find(conn, "r", min_loop=5)["loops"] == []
    conn.execute("MATCH (e:Event {id: 'r:4'}) SET e.payload_hash = 'different'")
    assert [l["n"] for l in hazards.find(conn, "r", min_loop=3)["loops"]] == [3]


# ---------------------------------------------------------------- the recorded runs
needs_store = pytest.mark.skipif(not STORE.exists(), reason="run: python -m blackbox record --scenario planted / control")


@pytest.fixture()
def conn(tmp_path):
    copy = tmp_path / "t.rl"
    shutil.copy(STORE, copy)
    c = open_store(copy)
    yield c
    c.close()


@needs_store
def test_planted_race_is_detected_exactly(conn):
    f = hazards.find(conn, "planted")
    assert [(s["reader"], s["read_seq"], s["other_agent"], s["overwritten_at"], s["write_seq"]) for s in f["stale_reads"]] == [("ada", 39, "ben", 57, 138)]
    assert f["stale_reads"][0]["stale_version"] == "planted:ledger/lineitem.py@v0"
    assert f["stale_reads"][0]["lost_version"] == "planted:ledger/lineitem.py@v1"


@needs_store
def test_control_run_yields_zero_hazards(conn):
    f = hazards.find(conn, "control")
    assert f["stale_reads"] == [] and f["loops"] == [] and f["hallucinations"] == []


@needs_store
def test_planted_loop_and_hallucination_are_found(conn):
    f = hazards.find(conn, "planted")
    assert [(l["agent"], l["n"]) for l in f["loops"]] == [("cy", 6)]
    (h,) = f["hallucinations"]
    assert h["missing"] == "round_half_up_cents" and sorted(h["agents"]) == ["ben", "cy"] and h["errors"] == 9


@needs_store
def test_hazards_are_materialised_as_edges_and_are_idempotent(conn):
    for _ in range(2):
        conn.autocommit = False
        hazards.materialise(conn, "planted", hazards.find(conn, "planted"))
        conn.commit()
        conn.autocommit = True
    n = lambda q: conn.execute(q).single()["n"]  # noqa: E731
    assert n("MATCH (:Event {run: 'planted'})-[r:STALE_READ]->() RETURN count(r) AS n") == 1
    assert n("MATCH (:Event {run: 'planted'})-[r:CLOBBERED]->() RETURN count(r) AS n") == 1
    assert n("MATCH (l:Loop {run: 'planted'}) RETURN count(l) AS n") == 1 and n("MATCH (:Loop {run: 'planted'})-[r:REPEATS]->() RETURN count(r) AS n") == 6


@needs_store
def test_blame_ranks_the_clobber_and_the_hallucination_first_with_evidence(conn):
    r = blame.blame(conn, "planted", "commit")
    top = r["candidates"]
    assert [c["seq"] for c in top[:2]] == [138, 68]
    assert any("CLOBBERED" in e for e in top[0]["evidence"])
    assert any("round_half_up_cents" in e for e in top[1]["evidence"])
    assert r["ancestors"]["count"] == 135 and r["descendants"]["count"] == 0
    assert "not a single proven root cause" in r["caveat"]


@needs_store
def test_blame_does_not_depend_on_having_run_hazards_first(conn):
    before = blame.blame(conn, "planted", "commit")["candidates"]
    conn.autocommit = False
    hazards.materialise(conn, "planted", hazards.find(conn, "planted"))
    conn.commit()
    conn.autocommit = True
    after = blame.blame(conn, "planted", "commit")["candidates"]
    assert [c["seq"] for c in before] == [c["seq"] for c in after]


@needs_store
def test_blame_cones_have_the_documented_counts(conn):
    r = blame.blame(conn, "planted", "step:cy.plan")
    assert r["target"]["kind"] == "message" and r["descendants"]["by_kind"]["file_write"] == 7 and r["descendants"]["by_kind"]["commit"] == 1
    assert blame.blame(conn, "planted", "commit")["ancestors"]["by_kind"]["file_write"] == 11


@needs_store
def test_blame_accepts_every_documented_target_form(conn):
    for target, kind in [("commit", "commit"), ("150", "commit"), ("step:ada.w_li", "tool_call"), ("file:ledger/lineitem.py", "file_write"),
                         ("file:ledger/lineitem.py:7", "file_write"),
                         ("test:tests/test_payments.py::test_installments_sum_to_total", "test_run")]:
        assert blame.resolve_target(conn, "planted", target)["kind"] == kind, target
    with pytest.raises(LookupError):
        blame.resolve_target(conn, "planted", "step:nope")


@needs_store
def test_reachability_is_instant_where_unbounded_paths_are_not(conn):
    """Guards the documented Relate finding: use SHORTEST 1 for cones, never an unbounded `*`."""
    import time
    t = time.perf_counter()
    n = conn.execute("MATCH p = SHORTEST 1 (t:Event {run: 'planted', kind: 'commit'})-[:DERIVED_FROM]->+(a:Event) RETURN count(DISTINCT a) AS n").single()["n"]
    assert n == 135 and time.perf_counter() - t < 2.0


@needs_store
def test_renderers_produce_readable_text(conn):
    text = render.blame(blame.blame(conn, "planted", "commit"))
    assert "Root-cause CANDIDATES" in text and "Descendant cone" in text and "Note:" in text
    out = render.hazards(hazards.find(conn, "planted"))
    assert "CLOBBERED [high]" in out and "could NOT be assessed" in out and "LOOP [high]" in out and "HALLUCINATED_API" in out
    assert "none found" in render.hazards(hazards.find(conn, "control"))