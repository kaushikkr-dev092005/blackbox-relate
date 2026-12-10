"""Phase 4 acceptance: the waste score (hand-computed fixture + recorded runs) and tamper-evidence (every attack, and the limit)."""
import json
import shutil
import subprocess
import sys
from hashlib import sha256
from pathlib import Path

import pytest

from blackbox.store import open_store
from blackbox.trace import verify, waste
from blackbox.trace.model import chain_hash

REPO = Path(__file__).resolve().parents[2]
STORE = REPO / "stores" / "trace.rl"
PINS = REPO / "stores" / "trace.pins.json"
needs_store = pytest.mark.skipif(not STORE.exists(), reason="run: python -m blackbox record --scenario planted / control")


# ---------------------------------------------------------------- waste: a fixture computed by hand
def fixture():
    """Agent a: reads F (1-3), writes F (4-6, v1, changes it), tests (7-9), commit (10). Everything contributes.
    Agent b: writes G (11-13, v1), then rewrites G with identical bytes twice (14-16, 17-19: v2, v3): two NO-OP writes.
    Agent b's final write of G (v3) is the final version of G, so the chain a->commit does not need b's writes.
    Agent c: reads H (20-22) and does nothing with it: 3 UNUSED events.
    Total 22 events; no-op = 6 (two writes of 3 events); unused = 3 + the b.w1 write (3) that nothing consumes = ... see asserts."""
    conn = open_store(":memory:")

    def ev(seq, agent, step, kind, payload="", **extra):
        conn.execute("CREATE (:Event {id: $id, run: 'r', seq: $s, agent: $a, step: $st, kind: $k, name: $k, payload: $p, payload_hash: $ph, payload_bytes: 10, "
                     "duration_ms: $d, input_hash: 'x', status: 'ok'})",
                     {"id": f"r:{seq}", "s": seq, "a": agent, "st": step, "k": kind, "p": payload or str(seq), "ph": sha256(str(seq).encode()).hexdigest(),
                      "d": extra.get("d", 0.0)})

    def edge(child, parent, rule):
        conn.execute("MATCH (a:Event {id: $a}), (b:Event {id: $b}) CREATE (a)-[:DERIVED_FROM {rule: $r}]->(b)", {"a": f"r:{child}", "b": f"r:{parent}", "r": rule})

    def version(vid, path, no, content, writer=None, supersedes=None):
        conn.execute("CREATE (:FileVersion {id: $id, run: 'r', path: $p, version_no: $n, content: $c, content_hash: $h})",
                     {"id": vid, "p": path, "n": no, "c": content, "h": sha256(content.encode()).hexdigest()})
        if writer:
            conn.execute("MATCH (e:Event {id: $e}), (v:FileVersion {id: $v}) CREATE (e)-[:WROTE]->(v)", {"e": f"r:{writer}", "v": vid})
        if supersedes:
            conn.execute("MATCH (a:FileVersion {id: $a}), (b:FileVersion {id: $b}) CREATE (a)-[:SUPERSEDES]->(b)", {"a": vid, "b": supersedes})

    for s in (1, 2, 3): ev(s, "a", "a.read", "file_read" if s == 2 else "tool_call", d=1.0)
    for s in (4, 5, 6): ev(s, "a", "a.write", "file_write" if s == 5 else "tool_call", d=2.0)
    for s in (7, 8, 9): ev(s, "a", "a.test", "test_run" if s == 8 else "tool_call", payload=json.dumps({"workspace": "w1"}), d=3.0)
    ev(10, "a", "a.commit", "commit")
    for s in (11, 12, 13): ev(s, "b", "b.w1", "file_write" if s == 12 else "tool_call", d=1.0)
    for s in (14, 15, 16): ev(s, "b", "b.w2", "file_write" if s == 15 else "tool_call", d=1.0)
    for s in (17, 18, 19): ev(s, "b", "b.w3", "file_write" if s == 18 else "tool_call", d=1.0)
    for s in (20, 21, 22): ev(s, "c", "c.read", "file_read" if s == 21 else "tool_call", d=0.5)
    for c, p in [(2, 1), (3, 2), (5, 4), (6, 5), (5, 3), (8, 7), (9, 8), (7, 6), (10, 9), (10, 6), (15, 14), (18, 17), (12, 11), (13, 12), (16, 15), (19, 18), (21, 20), (22, 21)]:
        edge(c, p, "consumes")
    version("r:F@v0", "F", 0, "old")
    version("r:F@v1", "F", 1, "new", writer=5, supersedes="r:F@v0")
    version("r:G@v1", "G", 1, "g", writer=12)
    version("r:G@v2", "G", 2, "g", writer=15, supersedes="r:G@v1")     # identical bytes: NO-OP
    version("r:G@v3", "G", 3, "g", writer=18, supersedes="r:G@v2")     # identical bytes: NO-OP, and the FINAL version of G
    return conn


def test_waste_matches_the_hand_computed_fixture():
    res = waste.analyse(fixture(), "r")
    cls = {}
    for e in res["events"]:
        cls.setdefault(e["step"], set()).add(e["class"])
    assert cls["a.read"] == cls["a.write"] == cls["a.test"] == cls["a.commit"] == {"contributing"}
    assert cls["b.w2"] == cls["b.w3"] == {"no_op"}                     # two writes that changed nothing (6 events)
    assert cls["c.read"] == {"unused"}                                  # read, never used (3 events)
    assert cls["b.w1"] == {"unused"}                                    # produced a version nothing downstream needs
    s = waste.summarise(res)
    assert s["no_op"]["events"] == 6 and s["unused"]["events"] == 6 and s["totals"]["events"] == 22
    assert s["no_op_pct"]["events"] == pytest.approx(27.3, abs=0.05)
    # hand-computed: no-op = two steps x 3 events x 1.0 ms = 6.0; total = 3x1.0 (a.read) + 3x2.0 (a.write) + 3x3.0 (a.test)
    # + 1x0.0 (commit) + 9x1.0 (b's three steps) + 3x0.5 (c.read) = 28.5
    assert s["no_op"]["duration_ms"] == 6.0 and s["totals"]["duration_ms"] == pytest.approx(28.5)   # measured fields only
    assert s["no_op"]["tool_calls"] == 4 and s["totals"]["tool_calls"] == 14 and s["totals"]["bytes"] == 220
    assert set(s["by_agent"]) == {"a", "b", "c"} and sum(s["by_agent"]["a"][c]["events"] for c in s["by_agent"]["a"]) == 10


def test_waste_never_reports_tokens_or_cost():
    s = waste.summarise(waste.analyse(fixture(), "r"))
    blob = json.dumps(s).lower()
    assert "token" not in blob and "cost" not in blob and "dollar" not in blob
    assert "not recorded" in waste.render(s, waste.analyse(fixture(), "r"))


def _test_run_graph(trees):
    """One agent running the tests on the given workspace digests, in order: the streak rule is run as the real Cypher."""
    conn = open_store(":memory:")
    for i, tree in enumerate(trees, 1):
        conn.execute("CREATE (:Event {id: $id, run: 'r', seq: $s, agent: 'a', step: $st, kind: 'test_run', workspace: $w})",
                     {"id": f"r:{i}", "s": i, "st": f"a.t{i}", "w": tree})
    return conn


def test_a_single_confirmation_rerun_is_not_waste():
    redundant = lambda trees: {r["step"] for r in (x.data() for x in _test_run_graph(trees).execute(
        waste.REDUNDANT_TESTS, {"run": "r", "min": waste.MIN_STREAK}).fetchall())}  # noqa: E731
    assert redundant(["w", "w"]) == set()                      # run, then one confirmation: not waste
    assert redundant(["w", "w", "w"]) == {"a.t2", "a.t3"}      # a streak of three: the first run is real, the rest redundant
    # the streak is "the same tree, at least three times", not "three in a row": a run on a different tree in between does not
    # reset it, because the agent still re-ran an identical workspace. Stated as a rule in docs/QUERIES.md.
    assert redundant(["w", "x", "w"]) == set()                 # only two runs on tree w, so below the threshold
    assert redundant(["w", "x", "w", "w"]) == {"a.t3", "a.t4"}
    assert redundant(["w", "w", "x", "w"]) == {"a.t2", "a.t4"}


@needs_store
def test_recorded_runs_planted_loop_is_waste_and_the_clean_control_has_none():
    c = open_store(STORE, read_only=True)
    planted = waste.summarise(waste.analyse(c, "planted"))
    control = waste.summarise(waste.analyse(c, "control"))
    c.close()
    assert planted["no_op"]["events"] == 40 and planted["no_op_pct"]["events"] == pytest.approx(26.7, abs=0.05)
    assert planted["by_agent"]["cy"]["no_op"]["events"] == 40 and planted["by_agent"]["ada"]["no_op"]["events"] == 0
    assert planted["reverted"]["events"] == 3 and planted["by_agent"]["ben"]["reverted"]["events"] == 3
    assert control["no_op"]["events"] == 0 and control["reverted"]["events"] == 0


@needs_store
def test_every_excluded_event_has_an_explanation():
    c = open_store(STORE, read_only=True)
    res = waste.analyse(c, "planted")
    c.close()
    assert all(e["why"] for e in res["events"])
    assert {e["class"] for e in res["events"]} == {"contributing", "no_op", "reverted", "unused"}


# ---------------------------------------------------------------- tamper evidence
@pytest.fixture()
def conn(tmp_path):
    shutil.copy(STORE, tmp_path / "t.rl")
    c = open_store(tmp_path / "t.rl")
    yield c
    c.close()


@needs_store
def test_the_committed_store_verifies_and_matches_its_pins():
    c = open_store(STORE, read_only=True)
    reports = verify.verify_store(c, pins=json.loads(PINS.read_text()))
    c.close()
    assert [(r.run, r.ok, r.events) for r in reports] == [
        ("config-kept", True, 4), ("config-lost", True, 4), ("config-withheld", True, 4),
        ("control", True, 103), ("fix-both", True, 150), ("fix-both-replay", True, 151), ("fix-hallucination", True, 150),
        ("fix-hallucination-replay", True, 150), ("fix-race", True, 150), ("fix-race-replay", True, 153), ("planted", True, 150)]
    assert all(len(r.checks) == 2 for r in reports)


ATTACKS = [
    ("edit a payload", "MATCH (e:Event {id: 'planted:40'}) SET e.payload = e.payload + ' '", 40),
    ("edit a payload and its payload_hash", "MATCH (e:Event {id: 'planted:40'}) SET e.payload = 'x', e.payload_hash = 'f' + substring(e.payload_hash, 1)", 40),
    ("change a status", "MATCH (e:Event {id: 'planted:60'}) SET e.status = 'fail'", 60),
    ("change an agent", "MATCH (e:Event {id: 'planted:80'}) SET e.agent = 'ada'", 80),
    ("delete an event", "MATCH (e:Event {id: 'planted:100'}) DETACH DELETE e", 100),
    ("delete a causal edge", "MATCH (:Event {id: 'planted:120'})-[d:DERIVED_FROM]->() WITH d LIMIT 1 DELETE d", 120),
    ("add a causal edge", "MATCH (a:Event {id: 'planted:30'}), (b:Event {id: 'planted:1'}) CREATE (a)-[:DERIVED_FROM {rule: 'forged', structural: false}]->(b)", 30),
    ("forge a forward-in-time edge", "MATCH (a:Event {id: 'planted:10'}), (b:Event {id: 'planted:140'}) CREATE (a)-[:DERIVED_FROM {rule: 'forged', structural: false}]->(b)", 10),
    ("re-point a file read", "MATCH (e:Event {id: 'planted:39'})-[r:READ]->(:FileVersion) DELETE r", 39),
    ("rewrite one hash", "MATCH (e:Event {id: 'planted:70'}) SET e.hash = 'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa'", 70),
    ("truncate: remove the last event", "MATCH (e:Event {id: 'planted:150'}) DETACH DELETE e", 150),
    ("change the run's head hash", "MATCH (r:Run {id: 'planted'}) SET r.head_hash = 'bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb'", 150),
]


@needs_store
@pytest.mark.parametrize("name, statement, first_broken", ATTACKS, ids=[a[0] for a in ATTACKS])
def test_every_tampering_attack_is_detected_at_the_right_event(conn, name, statement, first_broken):
    conn.execute(statement)
    rep = verify.verify_run(conn, "planted")
    assert not rep.ok and rep.first_broken == first_broken, (name, rep.problem)
    assert verify.verify_run(conn, "control").ok     # the other run in the same store is unaffected


@needs_store
def test_a_consistent_rewrite_is_the_documented_limit_and_the_pin_catches_it(conn):
    """Rewrite one payload and recompute every hash from there on: the store is self-consistent, so it verifies WITHOUT a pin.
    Only an externally pinned head hash catches it. This is why the docs say tamper-EVIDENT, not tamper-proof."""
    pinned = verify.heads(conn)["planted"]
    rows = [r.data() for r in conn.execute(verify.EVENTS, {"run": "planted"}).fetchall()]
    parents = {}
    for r in conn.execute("MATCH (a:Event {run: 'planted'})-[:DERIVED_FROM]->(b:Event) RETURN a.seq AS a, b.seq AS b").fetchall():
        d = r.data()
        parents.setdefault(d["a"], []).append(d["b"])
    rows[39]["payload"] += " [forged]"
    prev = rows[38]["hash"]
    for r in rows[39:]:
        r["payload_hash"] = sha256(r["payload"].encode()).hexdigest()
        core = {"run": "planted", "seq": r["seq"], "kind": r["kind"], "agent": r["agent"], "step": r["step"], "ekey": r["ekey"], "name": r["name"],
                "status": r["status"], "payload_hash": r["payload_hash"], "parents": sorted(parents.get(r["seq"], [])),
                "reads": sorted(x[len("planted:"):] for x in r["reads"]), "wrote": r["wrote"][len("planted:"):] if r["wrote"] else None}
        r["prev_hash"], r["hash"] = prev, chain_hash(core, prev)
        prev = r["hash"]
        conn.execute("MATCH (e:Event {run: 'planted', seq: $s}) SET e.payload = $p, e.payload_hash = $ph, e.prev_hash = $pv, e.hash = $h",
                     {"s": r["seq"], "p": r["payload"], "ph": r["payload_hash"], "pv": r["prev_hash"], "h": r["hash"]})
    conn.execute("MATCH (r:Run {id: 'planted'}) SET r.head_hash = $h", {"h": prev})
    assert verify.verify_store(conn, ["planted"])[0].ok, "a consistent rewrite is invisible to the store alone"
    caught = verify.verify_store(conn, ["planted"], pins={"planted": pinned})[0]
    assert not caught.ok and "pinned" in caught.problem


@needs_store
def test_the_pins_are_reproducible_from_a_fresh_execution_of_the_scenarios():
    """CI can recompute the pinned head hashes without trusting the committed store."""
    from blackbox.trace.engine import Engine
    from blackbox.trace.recorder import event_rows
    from blackbox.trace.scenarios import SCENARIOS
    pins = json.loads(PINS.read_text())
    for run, name in (("planted", "planted"), ("control", "control")):
        engine = Engine(SCENARIOS[name]())
        engine.run()
        assert event_rows(run, engine)[1] == pins[run]


# ---------------------------------------------------------------- the CLI contract
def cli(*args):
    return subprocess.run([sys.executable, "-m", "blackbox", *args], cwd=REPO, capture_output=True, text=True)


@needs_store
def test_verify_cli_exit_codes(tmp_path):
    ok = cli("verify", "--store", str(STORE), "--pin", str(PINS))
    assert ok.returncode == 0 and "11/11 runs intact" in ok.stdout and "all match" in ok.stdout
    bad = tmp_path / "bad.rl"
    shutil.copy(STORE, bad)
    c = open_store(bad)
    c.execute("MATCH (e:Event {id: 'planted:40'}) SET e.status = 'fail'")
    c.close()
    out = cli("verify", "--store", str(bad), "--pin", str(PINS))
    assert out.returncode == 1 and "TAMPERED  planted" in out.stdout and "first broken event: #40" in out.stdout
    assert cli("verify", "--store", str(REPO / "stores" / "demo-flight.rl")).returncode == 0     # the guard recording still verifies


@needs_store
def test_verify_reports_missing_and_unpinned_runs_and_respects_subset(tmp_path):
    pins = json.loads(PINS.read_text())
    pins["absent"] = pins.pop("control")
    path = tmp_path / "partial.json"
    path.write_text(json.dumps(pins))
    args = ("verify", "--store", str(STORE), "--pin", str(path))
    report = cli(*args)
    assert report.returncode == 1 and "all match" not in report.stdout
    assert "missing run" in report.stdout and "unpinned run" in report.stdout
    assert cli(*args, "--run", "planted").returncode == 0
    assert cli(*args, "--run", "control").returncode == 1
    assert cli(*args, "--run", "absent").returncode == 1
