"""The canned questions behind the viewer's "Ask the graph" panel, run against the committed trace store.

The browser runs the same text in Relate WASM (viewer/test/trace.test.mjs pins the same numbers), so a question that changed
meaning, or a store that drifted from the shipped viewer data, fails here first.
"""
import json
from pathlib import Path

import pytest

from blackbox.store import open_store
from blackbox.trace import questions, waste

ROOT = Path(__file__).resolve().parents[2]
STORE = ROOT / "stores" / "trace.rl"
pytestmark = pytest.mark.skipif(not STORE.exists(), reason="run: python scripts/build_trace_store.py")


@pytest.fixture(scope="module")
def conn():
    c = open_store(STORE, read_only=True)
    yield c
    c.close()


def ask(conn, qid, run, **kw):
    q = questions.by_id(qid)
    return [r.data() for r in conn.execute(q["cypher"], questions.bind(q, run, **kw)).fetchall()]


def test_who_broke_the_build_names_the_write_that_clobbered_another_agents_work(conn):
    rows = ask(conn, "who-broke-build", "planted")
    assert len(rows) == 11
    top = rows[0]
    assert (top["seq"], top["agent"], top["file"], top["clobbers"]) == (138, "ada", "ledger/lineitem.py", 1)
    assert rows[1]["seq"] == 57 and rows[1]["agent"] == "ben" and rows[1]["was_clobbered"] == 1
    assert top["last_test_run"] == 146


def test_who_broke_the_build_accuses_nobody_in_the_clean_control_run(conn):
    rows = ask(conn, "who-broke-build", "control")
    assert rows == []
    rows = ask(conn, "contributors", "control")
    assert len(rows) == 6 and all(r["clobbers"] == 0 and r["was_clobbered"] == 0 for r in rows)


def test_blast_radius_of_ben_write_57(conn):
    rows = ask(conn, "blast-radius", "planted", seq=57)
    assert len(rows) == 84
    assert rows[0]["seq"] == 58 and rows[0]["hops"] == 1
    assert all(r["seq"] > 57 for r in rows), "an effect can only come after its cause"


def test_stale_reads_finds_exactly_the_planted_race_and_none_in_control(conn):
    rows = ask(conn, "stale-reads", "planted")
    assert len(rows) == 1
    r = rows[0]
    assert (r["read_seq"], r["reader"], r["overwritten_at"], r["other_agent"], r["write_seq"]) == (39, "ada", 57, "ben", 138)
    assert (r["effect"], r["end_state"], r["severity"]) == ("removed", "still missing", "high")
    assert ask(conn, "stale-reads", "control") == []


def test_clobbers_are_supported_losses_only(conn):
    rows = ask(conn, "clobbers", "planted")
    assert [(r["write_seq"], r["lost_event"], r["effect"]) for r in rows] == [(138, 57, "removed")]
    assert ask(conn, "clobbers", "control") == []
    assert ask(conn, "assessments", "control") and all(r["verdict"] == "clean" for r in ask(conn, "assessments", "control"))


def test_loop_and_invented_api_are_found_in_planted_only(conn):
    loops = ask(conn, "loops", "planted")
    assert len(loops) == 1 and loops[0]["agent"] == "cy" and loops[0]["n"] == 6 and loops[0]["seqs"] == [73, 82, 91, 100, 109, 118]
    hall = ask(conn, "hallucinated-api", "planted")
    assert len(hall) == 1 and hall[0]["missing"] == "round_half_up_cents" and hall[0]["errors"] == 9
    for qid in ("loops", "hallucinated-api"):
        assert ask(conn, qid, "control") == []


def test_waste_question_agrees_with_the_waste_command_for_every_run(conn):
    runs = [r["id"] for r in (x.data() for x in conn.execute("MATCH (r:Run) RETURN r.id AS id").fetchall())]
    assert len(runs) == 11
    for run in runs:
        rows = ask(conn, "waste", run)
        by_class = {}
        for r in rows:
            by_class[r["class"]] = by_class.get(r["class"], 0) + r["events"]
        res = waste.analyse(conn, run)
        expect = {}
        for e in res["events"]:
            expect[e["class"]] = expect.get(e["class"], 0) + 1
        assert by_class == expect, run
    planted = {r["class"]: 0 for r in ask(conn, "waste", "planted")}
    for r in ask(conn, "waste", "planted"):
        planted[r["class"]] += r["events"]
    assert planted == {"contributing": 98, "no_op": 40, "reverted": 3, "unused": 9}


def test_commit_dependency_cone_per_agent(conn):
    rows = ask(conn, "commit-depends-on", "planted")
    assert {r["agent"]: r["ancestors"] for r in rows} == {"cy": 61, "ada": 38, "ben": 36}
    assert sum(r["ancestors"] for r in rows) == 135, "the commit cone is 135 ancestors (docs/CAUSALITY.md)"


def test_cones_of_the_clobbering_write(conn):
    p = {"run": "planted", "seq": 138}
    anc = [r.data() for r in conn.execute(questions.CONES["ancestors"], p).fetchall()]
    desc = [r.data() for r in conn.execute(questions.CONES["descendants"], p).fetchall()]
    assert (len(anc), len(desc)) == (45, 12)


def test_diff_numbers_for_the_race_fix_replay(conn):
    p = {"a": "planted", "b": "fix-race-replay"}
    align = [r.data() for r in conn.execute(questions.DIFFS["align"], p).fetchall()]
    added = [r.data() for r in conn.execute(questions.DIFFS["added"], p).fetchall()]
    same = conn.execute(questions.DIFFS["same_count"], p).single().data()["n"]
    flips = [r.data() for r in conn.execute(questions.DIFFS["test_flips"], p).fetchall()]
    assert (same, len(align), len(added)) == (138, 12, 3)
    assert [f["test"] for f in flips] == ["tests/test_validation.py::test_negative_unit_price_is_rejected"] or len(flips) == 1


def test_base_run_of_a_replay_is_the_recording(conn):
    row = conn.execute(questions.BASE_RUN, {"run": "fix-both-replay"}).single().data()
    assert row["base"] == "planted"


def test_shipped_questions_json_is_the_python_source():
    shipped = json.loads((ROOT / "viewer" / "data" / "questions.json").read_text(encoding="utf-8"))
    assert shipped["questions"] == json.loads(json.dumps(questions.QUESTIONS))
    assert shipped["cones"] == questions.CONES and shipped["diffs"] == questions.DIFFS and shipped["base_run"] == questions.BASE_RUN


def test_every_question_is_one_read_only_statement():
    import re
    for q in questions.QUESTIONS:
        text = q["cypher"]
        assert not re.search(r"\b(CREATE|MERGE|DELETE|DETACH|SET|REMOVE|DROP|CALL)\b", text), q["id"]
        assert text.count(";") == 0, q["id"]
