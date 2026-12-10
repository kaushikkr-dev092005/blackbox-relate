"""`python -m blackbox timeline`: print the recorded timeline of a guard recording."""
from __future__ import annotations

from pathlib import Path

from blackbox.store import open_store, rows


def print_timeline(store: str, up_to: int | None = None) -> int:
    conn = open_store(store, read_only=True)
    try:
        limit = up_to if up_to is not None else 10**9
        steps = rows(conn.execute(
            "MATCH (a:Agent)-[:EXECUTED]->(s:Step) WHERE s.seq <= $t "
            "RETURN s.seq AS seq, a.id AS agent, s.action AS action, s.outcome AS outcome, s.summary AS summary "
            "ORDER BY seq", {"t": limit}))
        print(f"{Path(str(store)).name}: {len(steps)} steps" + (f" (as of seq {up_to})" if up_to is not None else ""))
        for s in steps:
            flag = "!!" if s["outcome"] in ("rejected", "refused") else "  "
            print(f"{flag}#{s['seq']:03d} {s['agent']:<12} {s['action']:<15} {s['outcome']:<9} {s['summary']}")
        blocks = rows(conn.execute(
            "MATCH (s:Step)-[b:BLOCKED_BY]->(i:Invariant) WHERE s.seq <= $t "
            "RETURN s.seq AS seq, b.hops AS hops, b.path AS path, b.failing_test AS test, i.id AS inv ORDER BY seq",
            {"t": limit}))
        try:                                           # claims active at this point of the recording (stores written before claims have none)
            from blackbox import claims
            active = claims.claims_at(conn, limit if up_to is not None else 10**9)
            decided = rows(conn.execute("MATCH (d:ClaimDecision) WHERE d.seq <= $t RETURN d.seq AS seq, d.session AS session, d.path AS path, d.decision AS decision ORDER BY seq", {"t": limit}))
        except Exception:                              # noqa: BLE001  (no Claim label in an older recording)
            active, decided = [], []
        for d in decided:
            print(f"   claim decision: #{d['seq']:03d} {d['session']} -> {d['path']}: {d['decision']}")
        if active:
            print(f"   claims active{' as of seq ' + str(up_to) if up_to is not None else ' at the end'}: " + "; ".join(f"{c['path']} held by {c['session']} since #{c['granted_seq']}" for c in active))
        for b in blocks:
            print(f"   guard: #{b['seq']:03d} blocked by {b['inv']} ({b['hops']} hop(s)) path={b['path']}"
                  f" failing={b['test']}")
        return 0
    finally:
        conn.close()