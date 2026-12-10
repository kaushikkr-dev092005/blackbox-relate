"""Does the incremental replay equal a from-scratch run of the same decision?

Incremental replay re-executes only the events that depend on an intervention and reuses the recorded rest. That is only
worth showing if it gives the same answer as running everything again with the intervention applied. This module does both and compares:

    stable event keys, payload hashes, parent edges (with their rules), the final bytes of every file, and every test id with its outcome.

`understate` removes steps from the re-executed set on purpose, which is the proof that the comparison can fail. Two things can follow:
the reuse guard raises `ReplayLeak` because a reused event's recorded inputs changed (a step downstream of the change was left out), or
the replay completes but its files or tests differ from the from-scratch run (the step that applies the intervention was left out).
"""
from __future__ import annotations

import json

from blackbox.trace import replay
from blackbox.trace.engine import Engine, ReplayLeak
from blackbox.trace.scenarios import SCENARIOS


def signature(engine: Engine) -> list[tuple]:
    return [(e.ekey, e.payload_hash, tuple(sorted(e.parents))) for e in engine.events]


def final_tests(engine: Engine) -> dict[str, str]:
    runs = [e for e in engine.events if e.kind == "test_run"]
    return dict(sorted(runs[-1].tests.items())) if runs else {}


def final_files(engine: Engine) -> dict[str, str]:
    return {p: vs[-1].content for p, vs in sorted(engine.versions.items())}


def full_run(choice: dict) -> Engine:
    """Run the whole scenario from scratch with the choice's decisions marked wrong. Every step is executed."""
    engine = Engine(SCENARIOS["planted"](), tainted=None, wrong=set(choice["steps"]))
    engine.run()
    return engine


def incremental(conn, choice: dict, understate: list[str] | None = None) -> Engine:
    """Replay the choice's committed fork incrementally. `understate` names steps left out of the re-executed set (a deliberate mistake)."""
    run = choice["fork"]
    recorded = replay.load_recorded(conn, run)
    live = {r["step"] for rows in recorded.values() for r in rows if r["tainted"]}
    items = conn.execute("MATCH (r:Run {id: $r}) RETURN r.interventions AS items", {"r": run}).single()["items"]
    wrong = {i["step"] for i in json.loads(items) if i["mark_wrong"]}
    live -= set(understate or [])
    engine = Engine(SCENARIOS["planted"](), recorded=recorded, tainted=live, wrong=wrong)
    engine.run()
    return engine


def compare(conn, choice: dict, understate: list[str] | None = None) -> dict:
    """Incremental versus from-scratch for one choice (needs the committed fork in `conn`)."""
    try:
        inc = incremental(conn, choice, understate=understate)
    except ReplayLeak as exc:
        return {"choice": choice["id"], "equal": False, "leak": str(exc)}
    full = full_run(choice)
    si, sf = signature(inc), signature(full)
    ti, tf = final_tests(inc), final_tests(full)
    fi, ff = final_files(inc), final_files(full)
    same = {
        "same_event_keys": [s[0] for s in si] == [s[0] for s in sf],
        "same_payload_hashes": [s[1] for s in si] == [s[1] for s in sf],
        "same_parent_edges": [s[2] for s in si] == [s[2] for s in sf],
        "same_final_files": fi == ff,
        "same_test_outcomes": ti == tf,
    }
    return {"choice": choice["id"], "equal": all(same.values()), "leak": None, **same, "events": len(si), "full_events": len(sf),
            "files_compared": len(fi), "tests_compared": len(ti),
            "executed_incrementally": sum(1 for e in inc.events if not e.reused), "executed_from_scratch": len(full.events)}
