"""Check 1 of the real-agent coordination milestone: verify the 11-run store, in fresh processes, and prove derived hazard data is rebuilt identically.

    python evals/milestone/check_store.py [--out evals/milestone/store-check.json]

Everything printed is the observed result. Nothing here edits stores/trace.rl: the rebuild happens on a disposable copy.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BASELINE = "2ba7f64"
EXPECTED = {   # control -> (expected verdict, may it carry a CLOBBERED edge?)
    "config-lost": ("lost_update", True),
    "config-kept": ("stale_read_preserved", False),
    "config-withheld": ("unassessable", False),
}


def sh(*cmd: str) -> subprocess.CompletedProcess:
    return subprocess.run(list(cmd), cwd=ROOT, capture_output=True, text=True, encoding="utf-8")


def worker(snippet: str, *args: str) -> dict:
    """Run a snippet in a FRESH python process and return its JSON. Used so every observation is from a process that did not write the data."""
    p = subprocess.run([sys.executable, "-c", snippet, *args], cwd=ROOT, capture_output=True, text=True, encoding="utf-8")
    if p.returncode != 0:
        raise SystemExit(p.stderr)
    return json.loads(p.stdout)


SNAP = r"""
import json, sys
from blackbox.store import open_store
from blackbox.trace import hazards, verify
store, pins = sys.argv[1], json.load(open(sys.argv[2]))
c = open_store(store, read_only=True)
rows = lambda q: [r.data() for r in c.execute(q).fetchall()]
reports = verify.verify_store(c, pins=pins)
out = {
  "runs": sorted(r["id"] for r in rows("MATCH (r:Run) RETURN r.id AS id")),
  "heads": {r["id"]: r["h"] for r in rows("MATCH (r:Run) RETURN r.id AS id, r.head_hash AS h")},
  "chain_ok": {r.run: r.ok for r in reports},
  "chain_problems": {r.run: r.problem for r in reports if not r.ok},
  "clobbered_edges": rows("MATCH (a:Event)-[c:CLOBBERED]->(b:Event) RETURN a.run AS run, a.seq AS write, b.seq AS lost, c.effect AS effect, c.end_state AS end ORDER BY run, write, lost"),
  "stale_edges": rows("MATCH (a:Event)-[c:STALE_READ]->(b:Event) RETURN a.run AS run, a.seq AS read, b.seq AS by, c.effect AS effect ORDER BY run, read, by"),
  "assessed_edges": rows("MATCH (e:Event)-[:ASSESSED]->(a:Assessment) RETURN a.run AS run, e.seq AS write, a.verdict AS verdict, a.freshness AS freshness, a.effect AS effect, a.end_state AS end ORDER BY run, write"),
  "assessment_algo": {r["id"]: r["a"] for r in rows("MATCH (r:Run) RETURN r.id AS id, r.assessment_algo AS a")},
}
print(json.dumps(out, sort_keys=True))
"""

LIVE = r"""
import json, sys
from blackbox.store import open_store
from blackbox.trace import hazards
c = open_store(sys.argv[1], read_only=True)
out = {}
for run in sys.argv[2:]:
    f = hazards.find(c, run)
    out[run] = {"verdicts": {a["write_seq"]: a["verdict"] for a in f["assessments"]}, "clobbered": [(x["write_seq"], x["overwritten_at"], x["effect"]) for x in f["clobbered"]]}
print(json.dumps(out, sort_keys=True))
"""

REBUILD = r"""
import json, sys
from blackbox.store import open_store
from blackbox.trace import hazards, waste
c = open_store(sys.argv[1])
for run in [r["id"] for r in (x.data() for x in c.execute("MATCH (r:Run) WHERE r.kind <> 'fork' RETURN r.id AS id ORDER BY id").fetchall())]:
    c.autocommit = False
    try:
        hazards.materialise(c, run, hazards.find(c, run)); waste.materialise(c, run); c.commit()
    except BaseException:
        c.rollback(); raise
    finally:
        c.autocommit = True
c.close()
print(json.dumps({"ok": True}))
"""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "evals" / "milestone" / "store-check.json"))
    out_path = Path(ap.parse_args().out)
    ev: dict = {"candidate": sh("git", "rev-parse", "HEAD").stdout.strip(), "uncommitted_changes": [l for l in sh("git", "status", "--short").stdout.splitlines() if l.strip()]}
    store, pins = ROOT / "stores" / "trace.rl", ROOT / "stores" / "trace.pins.json"
    ev["store_sha256"] = hashlib.sha256(store.read_bytes()).hexdigest()

    # 1a. whole-store verification in a fresh process (the CLI command, exit code and text)
    v = sh(sys.executable, "-m", "blackbox", "verify", "--store", "stores/trace.rl", "--pin", "stores/trace.pins.json")
    ev["verify_cli"] = {"exit_code": v.returncode, "output": v.stdout.strip().splitlines()}
    snap = worker(SNAP, str(store), str(pins))
    pin_ids = sorted(json.loads(pins.read_text(encoding="utf-8")))
    ev["run_ids_match_pin_ids"] = snap["runs"] == pin_ids
    ev["run_ids"], ev["pin_ids"] = snap["runs"], pin_ids
    ev["run_count"], ev["pin_count"] = len(snap["runs"]), len(pin_ids)

    # 1b. the original eight heads against the baseline commit
    old = json.loads(sh("git", "show", f"{BASELINE}:stores/trace.pins.json").stdout)
    now = json.loads(pins.read_text(encoding="utf-8"))
    ev["baseline_commit"] = BASELINE
    ev["baseline_heads"] = {k: {"baseline": old[k], "now": now.get(k), "identical": old[k] == now.get(k)} for k in sorted(old)}
    ev["all_original_eight_identical"] = all(x["identical"] for x in ev["baseline_heads"].values()) and len(old) == 8
    ev["new_runs"] = sorted(set(now) - set(old))
    ev["store_heads_equal_pins"] = snap["heads"] == now

    # 1c. the three controls: expected versus observed (live computation AND the materialised edges stored in the committed store)
    live = worker(LIVE, str(store), *EXPECTED)
    controls = {}
    for run, (verdict, may_clobber) in EXPECTED.items():
        seqs = live[run]["verdicts"]
        last = seqs[str(max(map(int, seqs)))]
        stored = [a["verdict"] for a in snap["assessed_edges"] if a["run"] == run and a["write"] == max(map(int, seqs))]
        clob = [e for e in snap["clobbered_edges"] if e["run"] == run]
        controls[run] = {"expected_verdict": verdict, "observed_verdict_live": last, "observed_verdict_stored": stored[0] if stored else None,
                         "expected_clobbered_edge": may_clobber, "observed_clobbered_edges": clob, "pass": last == verdict and (stored[:1] == [verdict]) and (bool(clob) == may_clobber)}
    ev["controls"] = controls
    ev["kept_control_has_clobbered_edge"] = bool([e for e in snap["clobbered_edges"] if e["run"] == "config-kept"])

    # 1d. rebuild derived edges twice on a disposable copy, reopen between runs, compare
    with tempfile.TemporaryDirectory(prefix="bbx-milestone-") as tmp:
        copy = Path(tmp) / "copy.rl"
        shutil.copy(store, copy)
        before = worker(SNAP, str(copy), str(pins))
        worker(REBUILD, str(copy))
        first = worker(SNAP, str(copy), str(pins))               # a new process: the database was closed and reopened
        worker(REBUILD, str(copy))
        second = worker(SNAP, str(copy), str(pins))
        keys = ("clobbered_edges", "stale_edges", "assessed_edges", "heads", "chain_ok")
        ev["rebuild_twice"] = {"edge_sets_identical_after_each_rebuild": all(first[k] == second[k] for k in ("clobbered_edges", "stale_edges", "assessed_edges")),
                               "verdicts_identical": first["assessed_edges"] == second["assessed_edges"],
                               "event_chain_heads_identical_to_committed_pins": first["heads"] == now and second["heads"] == now,
                               "rebuilt_equals_committed_derived_data": all(first[k] == before[k] for k in ("clobbered_edges", "stale_edges", "assessed_edges")),
                               "all_chains_verify_after_rebuild": all(second["chain_ok"].values()),
                               "clobbered_edges": len(second["clobbered_edges"]), "stale_edges": len(second["stale_edges"]), "assessments": len(second["assessed_edges"]),
                               "kept_control_has_clobbered_edge_after_rebuild": bool([e for e in second["clobbered_edges"] if e["run"] == "config-kept"])}
        ev["committed_store_untouched"] = hashlib.sha256(store.read_bytes()).hexdigest() == ev["store_sha256"]

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(ev, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    ok = (ev["verify_cli"]["exit_code"] == 0 and ev["run_ids_match_pin_ids"] and ev["run_count"] == 11 and ev["all_original_eight_identical"] and ev["store_heads_equal_pins"]
          and all(c["pass"] for c in controls.values()) and not ev["kept_control_has_clobbered_edge"] and all(v for k, v in ev["rebuild_twice"].items() if isinstance(v, bool) and not k.startswith("kept"))
          and not ev["rebuild_twice"]["kept_control_has_clobbered_edge_after_rebuild"] and ev["committed_store_untouched"])
    print(json.dumps({k: ev[k] for k in ("candidate", "uncommitted_changes", "run_count", "pin_count", "run_ids_match_pin_ids", "all_original_eight_identical", "new_runs", "store_heads_equal_pins",
                                          "kept_control_has_clobbered_edge", "committed_store_untouched")}, indent=1))
    print(json.dumps(ev["controls"], indent=1))
    print(json.dumps(ev["rebuild_twice"], indent=1))
    print("verify exit", ev["verify_cli"]["exit_code"], "|", ev["verify_cli"]["output"][-2:])
    print("CHECK 1:", "VERIFIED" if ok else "FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
