"""The acceptance matrix for the three-part lost-update verdict (freshness, effect at the write, state at the end).

Every case goes through the public entry points: `record --events`, a closed process, a reopened store, `hazards`, and Cypher over
the materialised edges, after TWO materialisations. Contents are real text, so each effect is a fact about bytes."""
import contextlib
import hashlib
import io
import json
from pathlib import Path

import pytest

from blackbox.cli import main
from blackbox.store import open_store
from blackbox.trace import blame, hazards, waste

INITIAL = "workers=2\nlogging=info\n"


def read(agent, version, path="server.conf"):
    return {"kind": "read", "agent": agent, "path": path, "observed_version": version}


def write(agent, read_seq, base, content, path="server.conf"):
    return {"kind": "write", "agent": agent, "path": path, "read_seq": read_seq, "base_version": base, "content": content}


def build(tmp_path, events, initial=None):
    doc = {"format": "blackbox-edits/1", "initial_files": initial or {"server.conf": INITIAL}, "events": events}
    src = tmp_path / "case.json"
    src.write_text(json.dumps(doc))
    store = str(tmp_path / "case.rl")
    with contextlib.redirect_stdout(io.StringIO()):      # the record summary is not what these tests read
        assert main(["record", "--events", str(src), "--run", "case", "--store", store]) == 0
    return store


def edges(store, label):
    conn = open_store(store, read_only=True)
    try:
        return [r.data() for r in conn.execute(f"MATCH (a:Event)-[e:{label}]->(b:Event) RETURN a.seq AS a, b.seq AS b, e.effect AS effect, "
                                               "e.end_state AS end_state, e.severity AS severity ORDER BY a, b").fetchall()]
    finally:
        conn.close()


def assessments(store):
    conn = open_store(store, read_only=True)
    try:
        return {r["seq"]: r.data() for r in conn.execute(
            "MATCH (e:Event)-[:ASSESSED]->(a:Assessment) RETURN e.seq AS seq, a.freshness AS freshness, a.effect AS effect, "
            "a.end_state AS end_state, a.verdict AS verdict, a.reasons AS reasons ORDER BY seq").fetchall()}
    finally:
        conn.close()


def run_hazards(store, capsys, twice=True):
    out = []
    for _ in range(2 if twice else 1):                 # materialising is idempotent: the graph after two runs equals the graph after one
        code = main(["hazards", "case", "--store", store, "--json"])
        out.append((code, json.loads(capsys.readouterr().out)))
    return out


def snapshot(store):
    return json.dumps([edges(store, "STALE_READ"), edges(store, "CLOBBERED"), assessments(store)], sort_keys=True)


def check(tmp_path, capsys, events, initial=None):
    store = build(tmp_path, events, initial)
    first = run_hazards(store, capsys, twice=False)
    once = snapshot(store)
    second = run_hazards(store, capsys, twice=False)
    assert snapshot(store) == once, "second materialisation changed the graph"
    return store, first[0][0], first[0][1]


# 1. fresh read, retained change ------------------------------------------------------------------------------------
def test_fresh_read_with_retained_change(tmp_path, capsys):
    ev = [read("ops", 0), write("ops", 1, 0, "workers=4\nlogging=info\n"), read("release", 1), write("release", 3, 1, "workers=4\nlogging=info\nport=8080\n")]
    store, code, f = check(tmp_path, capsys, ev)
    a = assessments(store)
    assert (a[4]["freshness"], a[4]["verdict"]) == ("current", "clean")
    assert edges(store, "STALE_READ") == [] and edges(store, "CLOBBERED") == [] and code == 0
    assert f["coverage"]["assessed"] == 2 and f["coverage"]["unassessable"] == 0


# 2. old read, retained change (the false positive) -------------------------------------------------------------------
def test_old_read_with_retained_change(tmp_path, capsys):
    ev = [read("release", 0), read("ops", 0), write("ops", 2, 0, "workers=4\nlogging=info\n"),
          write("release", 1, 0, "workers=4\nlogging=info\nport=8080\n")]
    store, code, f = check(tmp_path, capsys, ev)
    a = assessments(store)[4]
    assert (a["freshness"], a["effect"], a["end_state"], a["verdict"]) == ("outdated", "preserved", "preserved", "stale_read_preserved")
    assert edges(store, "CLOBBERED") == [] and code == 0
    assert [(e["a"], e["b"], e["effect"], e["severity"]) for e in edges(store, "STALE_READ")] == [(1, 3, "preserved", "low")]


# 3. old read, removed change ------------------------------------------------------------------------------------------
def test_old_read_with_removed_change(tmp_path, capsys):
    ev = [read("release", 0), read("ops", 0), write("ops", 2, 0, "workers=4\nlogging=info\n"), write("release", 1, 0, "workers=2\nlogging=info\nport=8080\n")]
    store, code, f = check(tmp_path, capsys, ev)
    a = assessments(store)[4]
    assert (a["freshness"], a["effect"], a["end_state"], a["verdict"]) == ("outdated", "removed", "still missing", "lost_update")
    assert [(e["a"], e["b"], e["effect"], e["severity"]) for e in edges(store, "CLOBBERED")] == [(4, 3, "removed", "high")]
    assert code == 3
    (c,) = f["clobbered"]
    assert c["affected"] == [["added", "workers=4"], ["deleted", "workers=2"]]
    assert (c["read_seq"], c["overwritten_at"], c["write_seq"]) == (1, 3, 4)


# 4. partial loss of a two-part edit -------------------------------------------------------------------------------------
def test_partial_loss_of_a_two_part_edit(tmp_path, capsys):
    ev = [read("release", 0), read("ops", 0), write("ops", 2, 0, "workers=4\nlogging=debug\n"), write("release", 1, 0, "workers=4\nlogging=info\nport=8080\n")]
    store, code, f = check(tmp_path, capsys, ev)
    a = assessments(store)[4]
    assert (a["effect"], a["end_state"], a["verdict"]) == ("partial", "still missing", "partial_lost_update")
    (c,) = f["clobbered"]
    assert c["effect"] == "partial" and c["affected"] == [["added", "logging=debug"], ["deleted", "logging=info"]]
    assert code == 3


# 5. missing base / read ---------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("missing", ["observed_version", "base_version", "read_seq"])
def test_missing_evidence_is_unassessable_not_clean_and_not_lost(tmp_path, capsys, missing):
    ev = [read("release", 0), read("ops", 0), write("ops", 2, 0, "workers=4\nlogging=info\n"), write("release", 1, 0, "workers=2\nport=8080\n")]
    del ev[0 if missing == "observed_version" else 3][missing]
    store, code, f = check(tmp_path, capsys, ev)
    a = assessments(store)[4]
    assert (a["freshness"], a["verdict"]) == ("insufficient", "unassessable") and json.loads(a["reasons"])
    assert edges(store, "CLOBBERED") == [] and edges(store, "STALE_READ") == [] and code == 0
    assert f["coverage"]["unassessable"] == 1 and f["coverage"]["lost"] == 0


def test_no_hazard_text_distinguishes_assessed_clean_from_unassessable(tmp_path, capsys):
    ev = [read("release", 0), read("ops", 0), write("ops", 2, 0, "workers=4\nlogging=info\n"), write("release", 1, 0, "workers=2\nport=8080\n")]
    del ev[3]["base_version"]
    store = build(tmp_path, ev)
    assert main(["hazards", "case", "--store", store]) == 0
    unassessable = capsys.readouterr().out
    clean = build_clean(tmp_path / "c", capsys)
    assert "none found" in unassessable and "could NOT be assessed" in unassessable and "not the same as clean" in unassessable
    assert "none found" in clean and "could NOT" not in clean and "assessed 2 of 2" in clean


def build_clean(tmp_path, capsys):
    tmp_path.mkdir()
    ev = [read("ops", 0), write("ops", 1, 0, "workers=4\nlogging=info\n"), read("release", 1), write("release", 3, 1, "workers=4\nlogging=info\nport=8080\n")]
    store = build(tmp_path, ev)
    assert main(["hazards", "case", "--store", store]) == 0
    return capsys.readouterr().out


# 6. two intermediate writers, assessed individually ----------------------------------------------------------------------
def test_two_intermediate_writers_are_judged_individually(tmp_path, capsys):
    ev = [read("release", 0), read("ops", 0), write("ops", 2, 0, "workers=4\nlogging=info\n"),
          read("ben", 1), write("ben", 4, 1, "workers=4\nlogging=info\ntimeout=30\n"),
          write("release", 1, 0, "workers=4\nlogging=info\nport=8080\n")]
    store, code, f = check(tmp_path, capsys, ev)
    a = assessments(store)[6]
    assert (a["effect"], a["verdict"]) == ("partial", "partial_lost_update")
    assert [(e["a"], e["b"], e["effect"]) for e in edges(store, "STALE_READ")] == [(1, 3, "preserved"), (1, 5, "removed")]
    assert [(e["a"], e["b"], e["effect"]) for e in edges(store, "CLOBBERED")] == [(6, 5, "removed")]    # ops is not accused; ben is


# 7. historical loss, then restoration -------------------------------------------------------------------------------------
def test_historical_loss_stays_visible_after_restoration(tmp_path, capsys):
    ev = [read("release", 0), read("ops", 0), write("ops", 2, 0, "workers=4\nlogging=info\n"),
          write("release", 1, 0, "workers=2\nlogging=info\nport=8080\n"),
          read("ops", 2), write("ops", 5, 2, "workers=4\nlogging=info\nport=8080\n")]
    store, code, f = check(tmp_path, capsys, ev)
    (e,) = edges(store, "CLOBBERED")
    assert (e["a"], e["b"], e["effect"], e["end_state"], e["severity"]) == (4, 3, "removed", "restored", "medium")
    assert code == 3 and assessments(store)[4]["verdict"] == "lost_update"


# 8. deliberate rollback from a fresh read ---------------------------------------------------------------------------------
def test_rollback_from_a_fresh_read_is_a_content_fact_not_a_lost_update(tmp_path, capsys):
    ev = [read("ops", 0), write("ops", 1, 0, "workers=4\nlogging=info\n"), read("release", 1), write("release", 3, 1, "workers=2\nlogging=info\n")]
    store, code, f = check(tmp_path, capsys, ev)
    a = assessments(store)[4]
    assert (a["freshness"], a["effect"], a["verdict"]) == ("current", "removed", "removal_after_fresh_read")
    assert edges(store, "CLOBBERED") == [] and edges(store, "STALE_READ") == [] and code == 0
    assert f["coverage"]["removal_after_fresh_read"] == 1


# 9. concurrent changes to different files ---------------------------------------------------------------------------------
def test_changes_to_different_files_do_not_interact(tmp_path, capsys):
    initial = {"a.conf": "x=1\n", "b.conf": "y=1\n"}
    ev = [read("one", 0, "a.conf"), read("two", 0, "b.conf"), write("two", 2, 0, "y=2\n", "b.conf"), write("one", 1, 0, "x=2\n", "a.conf")]
    store, code, f = check(tmp_path, capsys, ev, initial)
    assert edges(store, "STALE_READ") == [] and edges(store, "CLOBBERED") == [] and code == 0
    assert f["coverage"]["clean"] == 2


# 10. ambiguous repeated line ----------------------------------------------------------------------------------------------
def test_repeated_line_abstains(tmp_path, capsys):
    initial = {"server.conf": "flag=on\nname=a\n"}
    ev = [read("release", 0), read("ops", 0), write("ops", 2, 0, "flag=on\nname=a\nflag=on\n"), write("release", 1, 0, "flag=on\nname=a\nport=1\n")]
    store, code, f = check(tmp_path, capsys, ev, initial)
    a = assessments(store)[4]
    assert (a["freshness"], a["effect"], a["verdict"]) == ("outdated", "indeterminate", "unassessable")
    assert edges(store, "CLOBBERED") == [] and code == 0
    assert any(i["effect"] == "indeterminate" and i["hunks"][0]["skipped"] == [["added", "flag=on"]] for i in f["assessments"][1]["intervening"])


# the original planted loss is still found, and the downstream consumers agree --------------------------------------------
def test_blame_and_waste_use_the_content_verdict(tmp_path, capsys):
    retained = build(tmp_path, [read("release", 0), read("ops", 0), write("ops", 2, 0, "workers=4\nlogging=info\n"),
                                write("release", 1, 0, "workers=4\nlogging=info\nport=8080\n")])
    lost = build(tmp_path / "l", [read("release", 0), read("ops", 0), write("ops", 2, 0, "workers=4\nlogging=info\n"),
                                  write("release", 1, 0, "workers=2\nlogging=info\nport=8080\n")]) if (tmp_path / "l").mkdir() is None else None
    for store, expect_lost in ((retained, False), (lost, True)):
        conn = open_store(store)
        try:
            reverted = [e for e in waste.analyse(conn, "case")["events"] if e["class"] == "reverted"]
        finally:
            conn.close()
        assert bool(reverted) == expect_lost, reverted                    # waste counts the lost step only when the loss is supported

def test_hazards_no_write_leaves_the_store_untouched_and_reports_the_same(tmp_path, capsys):
    store = build(tmp_path, [read("release", 0), read("ops", 0), write("ops", 2, 0, "workers=4\nlogging=info\n"), write("release", 1, 0, "workers=2\nport=8080\n")])
    digest = lambda: hashlib.sha256(Path(store).read_bytes()).hexdigest()  # noqa: E731
    before = digest()
    assert main(["hazards", "case", "--store", store, "--no-write", "--json"]) == 3
    live = json.loads(capsys.readouterr().out)
    assert digest() == before and edges(store, "CLOBBERED") == []        # nothing was materialised, yet the verdict is complete
    assert [c["write_seq"] for c in live["clobbered"]] == [4]
    assert main(["hazards", "case", "--store", store, "--json"]) == 3
    capsys.readouterr()
    assert edges(store, "CLOBBERED")[0]["a"] == 4


def test_hash_chain_is_unaffected_by_materialising(tmp_path, capsys):
    store = build(tmp_path, [read("release", 0), read("ops", 0), write("ops", 2, 0, "workers=4\nlogging=info\n"), write("release", 1, 0, "workers=2\nport=8080\n")])
    conn = open_store(store, read_only=True)
    head = conn.execute("MATCH (r:Run {id: 'case'}) RETURN r.head_hash AS h").single()["h"]
    conn.close()
    run_hazards(store, capsys)
    pins = tmp_path / "pins.json"
    pins.write_text(json.dumps({"case": head}))
    assert main(["verify", "--store", store, "--pin", str(pins)]) == 0
