import hashlib
import os
import subprocess
import sys
from pathlib import Path

import pytest

from blackbox import relatecli
from blackbox.store import open_store, rows

REPO = Path(__file__).resolve().parents[1]


def tree_hashes(root: Path) -> dict[str, str]:
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(root.rglob("*")) if p.is_file() and "__pycache__" not in p.parts}


@pytest.mark.slow
@pytest.mark.skipif(relatecli.find_relate() is None, reason="relate CLI not installed")
def test_demo_end_to_end(tmp_path):
    out = tmp_path / "flight.rl"
    before = tree_hashes(REPO / "demo-target")
    env = dict(os.environ, NO_COLOR="1", HTTP_PROXY="http://127.0.0.1:1",
               ALL_PROXY="http://127.0.0.1:1", NO_PROXY="")
    proc = subprocess.run(
        [sys.executable, "-m", "blackbox", "demo", "--target", str(tmp_path / "work"), "--live", str(tmp_path / "live"),
         "--out", str(out)], cwd=REPO, env=env, capture_output=True, text=True, timeout=300)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "INVARIANT_BREACH" in proc.stdout and "ACCEPTED" in proc.stdout
    assert out.is_file() and (tmp_path / "live").is_dir()
    conn = open_store(out, read_only=True)
    steps = rows(conn.execute("MATCH (a:Agent)-[:EXECUTED]->(s:Step) RETURN a.id AS a, s.seq AS seq, s.action AS act, "
                              "s.outcome AS out ORDER BY seq"))
    assert [s["seq"] for s in steps] == list(range(1, len(steps) + 1))
    assert {s["a"] for s in steps} == {"investigator", "patcher", "verifier"}
    runs = rows(conn.execute("MATCH (:Step)-[:RAN]->(t:TestRun) RETURN t.seq AS seq, t.failed AS failed ORDER BY seq"))
    assert runs[0]["failed"] == 4 and runs[-1]["failed"] == 0
    rejected = rows(conn.execute("MATCH (s:Step {outcome: 'rejected'})-[:BLOCKED_BY]->(:Invariant) RETURN s.seq AS seq"))
    modified = rows(conn.execute("MATCH (s:Step)-[:MODIFIED]->(y:Symbol) RETURN s.seq AS seq, y.id AS sym"))
    assert rejected and all(r["seq"] not in {m["seq"] for m in modified} for r in rejected)
    assert [m["sym"] for m in modified] == ["ledger.lineitem.line_total"]
    conn.close()
    # the pristine demo target is untouched: the agents edited a working copy, and it really was edited
    assert tree_hashes(REPO / "demo-target") == before
    assert tree_hashes(tmp_path / "work") != before