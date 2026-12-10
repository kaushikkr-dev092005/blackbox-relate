"""First red test of the clobber work: an outdated read whose write RETAINS the intervening change is not a lost update.

The config race of examples/config-race.json, with one difference: Release's final bytes keep Ops' `workers=4`
and add `port=8080`. Release cited an old read and base 0, but nothing was lost. Through public record/import, a closed
process, a reopened store, `hazards`, and the materialised edges.
"""
import json
from pathlib import Path

from blackbox.cli import main
from blackbox.store import open_store

EXAMPLE = Path(__file__).resolve().parents[2] / "examples/config-race.json"


def retained_change(tmp_path):
    doc = json.loads(EXAMPLE.read_text())
    doc["events"][3]["content"] = "workers=4\nport=8080\n"
    source = tmp_path / "retained.json"
    source.write_text(json.dumps(doc))
    return source


def test_old_read_with_retained_change_is_not_reported_as_lost(tmp_path, capsys):
    store = str(tmp_path / "retained.rl")
    assert main(["record", "--events", str(retained_change(tmp_path)), "--store", store]) == 0
    capsys.readouterr()
    assert main(["hazards", "retained", "--store", store]) in (0, 3)
    text = capsys.readouterr().out
    conn = open_store(store, read_only=True)          # a new connection to the closed, reopened store
    try:
        clobbered = conn.execute("MATCH ()-[c:CLOBBERED]->() RETURN count(c) AS n").single()["n"]
    finally:
        conn.close()
    assert "losing" not in text and "removed that change" not in text and "CLOBBERED [" not in text and "lost update" not in text, text
    assert clobbered == 0, "a CLOBBERED edge was written although the write kept `workers=4`"
