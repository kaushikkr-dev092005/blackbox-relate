"""CLI for the causal trace subsystem. Registered onto `python -m blackbox` by blackbox/cli.py."""
from __future__ import annotations

import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
DEFAULT_STORE = str(REPO / "stores" / "trace.rl")


def add_arguments(sub) -> None:
    p = sub.add_parser("record", help="execute a scripted multi-agent scenario for real and record it as a causal graph")
    p.add_argument("--scenario", choices=["planted", "control"], required=True)
    p.add_argument("--run", default=None, help="run id (default: the scenario name)")
    p.add_argument("--store", default=DEFAULT_STORE)
    p.set_defaults(fn=cmd_record)

    p = sub.add_parser("runs", help="list the runs in a trace store")
    p.add_argument("--store", default=DEFAULT_STORE)
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_runs)

    p = sub.add_parser("counts", help="per-type node and edge counts of a run (the Phase 1 acceptance query)")
    p.add_argument("run")
    p.add_argument("--store", default=DEFAULT_STORE)
    p.set_defaults(fn=cmd_counts)


def cmd_record(args) -> int:
    from blackbox.store import StoreLocked
    from blackbox.trace.recorder import record
    from blackbox.trace.scenarios import SCENARIOS

    run = args.run or args.scenario
    scenario = SCENARIOS[args.scenario]()
    try:
        summary = record(scenario, run, args.store, kind="recorded" if scenario.planted else "control")
    except StoreLocked as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 5
    print(json.dumps(summary, indent=2))
    return 0


def cmd_runs(args) -> int:
    from blackbox.store import open_store

    conn = open_store(args.store, read_only=True)
    rows = [r.data() for r in conn.execute(
        "MATCH (r:Run) OPTIONAL MATCH (r)-[f:FORKED_FROM]->(p:Run) "
        "RETURN r.id AS run, r.kind AS kind, r.events AS events, p.id AS forked_from, f.at_seq AS at_seq, r.scenario AS scenario "
        "ORDER BY run").fetchall()]
    conn.close()
    if args.json:
        print(json.dumps(rows, indent=2))
    else:
        for r in rows:
            fork = f"  forked from {r['forked_from']} at seq {r['at_seq']}" if r["forked_from"] else ""
            print(f"{r['run']:<22} {r['kind']:<10} {r['events']:>4} events  scenario={r['scenario']}{fork}")
    return 0


def cmd_counts(args) -> int:
    from blackbox.store import open_store
    from blackbox.trace.counts import run_counts

    conn = open_store(args.store, read_only=True)
    print(json.dumps(run_counts(conn, args.run), indent=2))
    conn.close()
    return 0
