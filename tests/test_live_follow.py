"""README claim: while the gateway writes the live DIRECTORY store, a second process can follow it with
`relate --read-only=live`, and a second writer is refused (exit code 5)."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from blackbox import relatecli
from blackbox.gateway import Gateway

pytestmark = pytest.mark.skipif(relatecli.find_relate() is None, reason="relate CLI not installed")


def steps_seen(db: Path, mode: str) -> int:
    out = subprocess.run([relatecli.find_relate(), "--database", str(db), mode, "--mode", "envelope",
                          "MATCH (s:Step) RETURN count(s) AS c"], capture_output=True, text=True, env=relatecli.env())
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)["rows"][0]["c"]


def test_live_follower_sees_the_gateway_write_and_a_second_writer_is_refused(tmp_path, seeded):
    live = tmp_path / "live"
    subprocess.run([relatecli.find_relate(), "clone", str(seeded[0]), str(live)], check=True, capture_output=True,
                   env=relatecli.env())  # .rl -> directory store, as `demo` uses for the live run
    tree = tmp_path / "tree"
    shutil.copytree(Path(__file__).resolve().parents[1] / "demo-target", tree, ignore=shutil.ignore_patterns("__pycache__"))
    gw = Gateway(live, tree)
    try:
        assert steps_seen(live, "--read-only=live") == 0
        gw.record_inspection("investigator", ["ledger.money.round_money"], "look")
        assert steps_seen(live, "--read-only=live") == 1
        refused = subprocess.run([relatecli.find_relate(), "--database", str(live), "--mode", "envelope",
                                  "MATCH (n) RETURN count(n) AS c"], capture_output=True, text=True, env=relatecli.env())
        assert refused.returncode == 5 and "locked" in refused.stdout
    finally:
        gw.close()
