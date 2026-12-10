"""A store recorded before the three-part verdict still has the old CLOBBERED edges. Readers must not trust them, the migration
must replace only derived data, and every pinned hash must still verify afterwards (proved on a copy)."""
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from blackbox.cli import main
from blackbox.store import open_store
from blackbox.trace import effects, hazards

ROOT = Path(__file__).resolve().parents[2]
BASELINE = "2ba7f64"     # the reviewed baseline: stores/trace.rl with order-only STALE_READ / CLOBBERED edges


@pytest.fixture(scope="module")
def old_store(tmp_path_factory):
    out = tmp_path_factory.mktemp("old") / "old.rl"
    pins = out.with_suffix(".pins.json")
    try:
        out.write_bytes(subprocess.check_output(["git", "show", f"{BASELINE}:stores/trace.rl"], cwd=ROOT, stderr=subprocess.DEVNULL))
        pins.write_bytes(subprocess.check_output(["git", "show", f"{BASELINE}:stores/trace.pins.json"], cwd=ROOT, stderr=subprocess.DEVNULL))
    except (OSError, subprocess.CalledProcessError):
        pytest.skip(f"commit {BASELINE} is not available in this checkout (shallow clone)")
    return out


def test_the_old_store_carries_derived_edges_from_the_old_rule_and_says_so(old_store):
    conn = open_store(old_store, read_only=True)
    try:
        assert conn.execute("MATCH ()-[c:CLOBBERED]->() RETURN count(c) AS n").single()["n"] == 1
        assert conn.execute("MATCH ()-[c:CLOBBERED]->() RETURN c.algo AS a").single()["a"] is None
        assert hazards.stale_derived(conn, "planted") is True and hazards.stale_derived(conn, "control") is True
    finally:
        conn.close()


def test_read_only_readers_recompute_and_do_not_write(old_store, capsys):
    before = old_store.read_bytes()
    assert main(["hazards", "planted", "--store", str(old_store), "--no-write", "--json"]) == 3
    found = json.loads(capsys.readouterr().out)
    assert [(c["write_seq"], c["overwritten_at"], c["effect"]) for c in found["clobbered"]] == [(138, 57, "removed")]
    assert found["algo"] == effects.ALGO and old_store.read_bytes() == before


def test_migration_on_a_copy_replaces_only_derived_data_and_every_pin_still_verifies(old_store, tmp_path):
    copy = tmp_path / "copy.rl"
    shutil.copy(old_store, copy)
    pins = tmp_path / "pins.json"
    shutil.copy(old_store.with_suffix(".pins.json"), pins)
    proc = subprocess.run([sys.executable, str(ROOT / "scripts" / "migrate_derived.py"), "--store", str(copy), "--pin", str(pins)],
                          capture_output=True, text=True, cwd=ROOT)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    report = json.loads(proc.stdout)
    assert report["planted"]["was_stale"] is True and report["planted"]["clobbered"] == 1 and report["control"]["clobbered"] == 0
    conn = open_store(copy, read_only=True)
    try:
        assert hazards.stale_derived(conn, "planted") is False
        assert conn.execute("MATCH ()-[c:CLOBBERED {algo: 'assess/2'}]->() RETURN count(c) AS n").single()["n"] >= 1
        assert conn.execute("MATCH ()-[c:CLOBBERED]->() WHERE c.algo IS NULL RETURN count(c) AS n").single()["n"] == 0
    finally:
        conn.close()
    assert main(["verify", "--store", str(copy), "--pin", str(pins)]) == 0          # recorded history and the pinned heads are untouched
    again = subprocess.run([sys.executable, str(ROOT / "scripts" / "migrate_derived.py"), "--store", str(copy), "--pin", str(pins)], capture_output=True, text=True, cwd=ROOT)
    assert again.returncode == 0 and json.loads(again.stdout)["planted"]["was_stale"] is False      # idempotent


def test_migration_refuses_a_store_that_does_not_verify(old_store, tmp_path):
    copy = tmp_path / "bad.rl"
    shutil.copy(old_store, copy)
    bad = tmp_path / "bad.pins.json"
    pins = json.loads(old_store.with_suffix(".pins.json").read_text())
    pins["planted"] = "0" * 64
    bad.write_text(json.dumps(pins))
    proc = subprocess.run([sys.executable, str(ROOT / "scripts" / "migrate_derived.py"), "--store", str(copy), "--pin", str(bad)], capture_output=True, text=True, cwd=ROOT)
    assert proc.returncode != 0 and "refusing to migrate" in (proc.stdout + proc.stderr)
