import json
import shutil
from pathlib import Path

import pytest

from blackbox import queries
from blackbox.export import checksum, counts, export_graph_json, read_graph, replay_check, replay_graph_json
from blackbox.store import open_store
from blackbox.verify import run_verify

FLIGHT = Path(__file__).resolve().parents[1] / "stores" / "demo-flight.rl"
needs_flight = pytest.mark.skipif(not FLIGHT.exists(), reason="run `python -m blackbox demo` first")


@needs_flight
def test_export_then_replay_into_memory_reproduces_counts_and_checksum(tmp_path):
    out = tmp_path / "g.graph.json"
    doc = export_graph_json(FLIGHT, out)
    loaded = json.loads(out.read_text(encoding="utf-8"))
    mem = open_store(":memory:")
    replay_graph_json(loaded, mem)
    again = read_graph(mem)
    assert counts(again) == doc["counts"] == loaded["counts"]
    assert checksum(again) == doc["checksum"] == loaded["checksum"]
    mem.close()
    assert replay_check(FLIGHT)["checksum_equal"]


@needs_flight
def test_replayed_graph_answers_queries_including_vector_search(tmp_path):
    doc = export_graph_json(FLIGHT, tmp_path / "g.json")
    mem = open_store(":memory:")
    replay_graph_json(doc | json.loads((tmp_path / "g.json").read_text(encoding="utf-8")), mem)
    assert len(queries.run_preset(mem, "Q2")) == 8
    assert queries.run_preset(mem, "Q3")[0]["path_length"] == 4
    assert queries.run_preset(mem, "Q4")[0]["incident"].startswith("INC-")
    mem.close()


def test_checksum_changes_when_the_graph_changes():
    a = {"nodes": [{"label": "X", "id": "1", "props": {"v": 1}}], "relationships": []}
    b = {"nodes": [{"label": "X", "id": "1", "props": {"v": 2}}], "relationships": []}
    assert checksum(a) != checksum(b) and checksum(a) == checksum(json.loads(json.dumps(a)))


def test_replay_rejects_an_unknown_format():
    with pytest.raises(ValueError):
        replay_graph_json({"format": "other"}, open_store(":memory:"))


# ----- verify must be able to fail -------------------------------------------------------

@needs_flight
def test_verify_passes_on_the_committed_recording(capsys):
    assert run_verify(FLIGHT) == 0
    assert "12/12 checks passed" in capsys.readouterr().out


def _tampered(tmp_path, statement):
    copy = tmp_path / "t.rl"
    shutil.copy(FLIGHT, copy)
    conn = open_store(copy)
    conn.execute(statement)
    conn.close()
    return copy


@needs_flight
@pytest.mark.parametrize("statement, expect", [
    ("MATCH (s:Step {seq: 4}) DETACH DELETE s", "seq is gapless"),
    ("MATCH ()-[b:BLOCKED_BY]->() DELETE b", "INVARIANT_BREACH rejection exists"),
    ("MATCH (s:Step {outcome: 'rejected'}), (y:Symbol {id: 'ledger.money.round_money'}) "
     "CREATE (s)-[:MODIFIED {seq: 8}]->(y)", "no rejected edit appears as MODIFIED"),
    ("MATCH (t:TestRun {seq: 10}) SET t.failed = 2", "final test run has zero failures"),
    ("MATCH (h:HistoricalIncident {id: 'INC-001'}) SET h.synthetic = false", "labelled synthetic"),
])
def test_verify_fails_on_tampered_stores(tmp_path, capsys, statement, expect):
    assert run_verify(_tampered(tmp_path, statement)) == 1
    out = capsys.readouterr().out
    assert any(line.startswith("FAIL") and expect in line for line in out.splitlines()), out