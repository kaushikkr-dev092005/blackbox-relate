"""Build the committed demonstration store `stores/trace.rl` from scratch, deterministically.

Records the planted and control runs for real (real file operations, real `pytest`), then derives the counterfactual runs
with the same CLI operations a user would run: fork, intervene, taint, replay. Finally it verifies every chain.
Every run in the store is therefore the product of an actual command, not hand-built data.

Run: python scripts/build_trace_store.py [--store PATH]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from blackbox.store import open_store  # noqa: E402
from blackbox.trace import fork, hazards, incident, replay, verify, waste  # noqa: E402
from blackbox.trace.ingest import import_trace  # noqa: E402
from blackbox.trace.recorder import record  # noqa: E402
from blackbox.trace.scenarios import SCENARIOS  # noqa: E402

# (fork name, fork point, steps marked wrong): the single source is blackbox/trace/incident.py, shared with lackbox reproduce.
COUNTERFACTUALS = list(incident.COUNTERFACTUALS.values())


def tx(conn, fn):
    conn.autocommit = False
    try:
        out = fn()
        conn.commit()
        return out
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.autocommit = True


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--store", default=str(ROOT / "stores" / "trace.rl"))
    args = ap.parse_args()
    store = Path(args.store)
    if store.exists():
        store.unlink()
    record(SCENARIOS["planted"](), "planted", store, kind="recorded")
    record(SCENARIOS["control"](), "control", store, kind="control")
    for control in incident.CONTROLS.values():      # the same lost-update rule on three small edit logs: a real loss, a kept change, withheld evidence
        import_trace(ROOT / control["source"], control["run"], store)
    conn = open_store(store)
    try:
        # materialise the hazards of the recorded run so the viewer and `blame` can read them from the graph
        tx(conn, lambda: hazards.materialise(conn, "planted", hazards.find(conn, "planted")))
        # and each event's waste class, so the viewer's heatmap is a plain aggregation over the graph

        scenario = SCENARIOS["planted"]()
        for name, at, steps in COUNTERFACTUALS:
            tx(conn, lambda: fork.fork_run(conn, "planted", name, at))
            for s in steps:
                tx(conn, lambda s=s: fork.intervene(conn, name, f"step:{s}", mark_wrong=True))
            taint = tx(conn, lambda: fork.taint(conn, name))
            result = replay.replay(conn, scenario, name, "scripted")
            tx(conn, lambda: replay.commit_replay(conn, result, name, f"{name}-replay", "planted", at))
            print(f"{name}: tainted {taint['tainted_events']}, re-executed {result.reexecuted_events}/{result.recorded_total} "
                  f"({result.reexecuted_pct}%), reused {result.reused_events}")
        for run_id in [r["id"] for r in (x.data() for x in conn.execute("MATCH (r:Run) RETURN r.id AS id ORDER BY id").fetchall())]:
            tx(conn, lambda r=run_id: waste.materialise(conn, r))
        for run_id in [r["id"] for r in (x.data() for x in conn.execute("MATCH (r:Run) WHERE r.kind <> 'fork' RETURN r.id AS id ORDER BY id").fetchall())]:
            tx(conn, lambda r=run_id: hazards.materialise(conn, r, hazards.find(conn, r)))   # every executed run: assessments, edges, coverage
        reports = verify.verify_store(conn)
        print(verify.render(reports))
        if not all(r.ok for r in reports):
            return 1
        pins = {r["id"]: r["h"] for r in (x.data() for x in conn.execute("MATCH (r:Run) RETURN r.id AS id, r.head_hash AS h ORDER BY id").fetchall())}
    finally:
        conn.close()
    pins_path = store.with_suffix(".pins.json")
    pins_path.write_text(json.dumps({k: v for k, v in sorted(pins.items())}, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(f"wrote {store.name} and {pins_path.name} ({len(pins)} runs)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
