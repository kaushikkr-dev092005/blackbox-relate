import json
from pathlib import Path
import subprocess
import sys

import pytest

from blackbox.cli import main

EXAMPLE = Path(__file__).resolve().parents[2] / "examples/config-race.json"


def test_example_matches_capture_from_disk():
    output = subprocess.check_output([sys.executable, str(EXAMPLE.with_name("capture_config.py"))])
    assert json.loads(output) == json.loads(EXAMPLE.read_text())


@pytest.mark.parametrize("missing", [None, "observed_version", "base_version", "read_seq"])
def test_record_then_reopen_and_classify_each_edit(tmp_path, capsys, missing):
    doc = json.loads(EXAMPLE.read_text())
    if missing:
        del doc["events"][0 if missing == "observed_version" else 3][missing]
    source = tmp_path / "input.json"
    source.write_text(json.dumps(doc))
    store = str(tmp_path / "test.rl")
    assert main(["record", "--events", str(source), "--store", store]) == 0
    summary = json.loads(capsys.readouterr().out)
    assert main(["edit-bases", "input", "--store", store]) == 0
    first, second = json.loads(capsys.readouterr().out)
    assert first["finding"] == "current read"
    assert second["finding"] == ("insufficient evidence" if missing else "outdated read")
    assert (second["edit"], second["file"], second["previous_head"]) == (4, "server.conf", 1)
    assert main(["hazards", "input", "--store", store, "--no-write", "--json"]) == (0 if missing else 3)
    assert len(json.loads(capsys.readouterr().out)["stale_reads"]) == (0 if missing else 1)
    assert main(["record", "--events", str(source), "--store", store]) == 2
    pins = tmp_path / "pins.json"
    pins.write_text(json.dumps({"input": summary["head_hash"]}))
    assert main(["verify", "--store", store, "--pin", str(pins)]) == 0


def test_conflicting_read_and_base_rejected_before_store_creation(tmp_path):
    doc = json.loads(EXAMPLE.read_text())
    doc["events"][3]["base_version"] = 1
    source, store = tmp_path / "bad.json", tmp_path / "bad.rl"
    source.write_text(json.dumps(doc))
    assert main(["record", "--events", str(source), "--store", str(store)]) == 2
    assert not store.exists()
