"""Investigator: runs the tests, narrows the cause using coverage in the graph, locks invariants, publishes a root cause."""
from __future__ import annotations

import re

from blackbox.agents.common import Policy, run_policy, log, think

ROLE = "investigator"

COMMON_COVERAGE = (
    "MATCH (t:TestCase)-[:COVERS]->(s:Symbol) WHERE t.id IN $failed "
    "WITH s, count(DISTINCT t) AS n WHERE n = $count RETURN s.id AS id ORDER BY id")

# Passing tests that pin rounding behaviour ('half_even' in the name) and cover a symbol next to a suspect.
NEIGHBOUR_TESTS = (
    "MATCH (c:Symbol) WHERE c.id IN $cands "
    "MATCH (c)-[:CALLS]-(n:Symbol)<-[:COVERS]-(t:TestCase) "
    "WHERE t.outcome_at_seed = 'passed' AND t.name CONTAINS 'half_even' AND NOT n.id IN $cands "
    "MATCH (t)-[:COVERS]->(x:Symbol) "
    "RETURN n.id AS sym, t.nodeid AS test, count(DISTINCT x) AS cc ORDER BY sym, cc, test")


def docstring(source: str) -> str:
    m = re.search(r'"""(.*?)"""', source, re.S)
    return m.group(1).strip() if m else ""


async def main(c) -> int:
    run = await c.call("record_test_run", agent=ROLE, scope="all")
    log(ROLE, run["seq"], "tests", f"{run['passed']} passed, {run['failed']} failed")
    failed = [f["nodeid"] for f in run["failures"]]
    fids = [f["id"] for f in run["failures"]]
    for f in run["failures"]:
        log(ROLE, run["seq"], "failure", f"{f['nodeid']}: {f['message'].split(' | ')[0]}")
    await think()

    cands = [r["id"] for r in await c.read(COMMON_COVERAGE, failed=failed, count=len(failed))]
    log(ROLE, c.head_seq, "graph", f"symbols executed by all {len(failed)} failing tests: {', '.join(cands)}")
    sources = {s: (await c.call("get_source", symbol_id=s))["source"] for s in cands}
    ins = await c.call("record_inspection", agent=ROLE, symbol_ids=cands, note="inspected symbols shared by every failing test")
    log(ROLE, ins["seq"], "inspect", ", ".join(cands))
    await think()

    h1 = await c.call("hypothesize", agent=ROLE, confidence=0.45, explains_failure_ids=fids,
                      text=f"All {len(failed)} failures run through {', '.join(cands)}; the fault is one of these.")
    log(ROLE, h1["seq"], "hypothesis", "confidence 0.45: the fault is among the shared symbols")
    await think()

    rows = await c.read(NEIGHBOUR_TESTS, cands=cands)
    chosen: dict[str, str] = {}
    for r in rows:  # rows are ordered by (symbol, fewest covered symbols): keep the most focused test per symbol
        chosen.setdefault(r["sym"], r["test"])
    locked = []
    for sym, test in chosen.items():
        why = docstring((await c.call("get_source", symbol_id=sym))["source"]) or "its rounding behaviour is relied on"
        lock = await c.call("lock_invariant", agent=ROLE, symbol_id=sym, test_nodeid=test,
                            statement=f"{sym} must stay as is: {why} (pinned by {test.split('::')[-1]})")
        log(ROLE, lock["seq"], "lock", f"{sym} protected by {test.split('::')[-1]}" if lock["locked"] else lock["message"])
        if lock["locked"]:
            locked.append(sym)
        await think()

    promise = [s for s, src in sources.items() if re.search(r"round up|half[- ]?up", docstring(src), re.I)]
    rounding = [s for s, src in sources.items() if "ROUND_HALF_EVEN" in src]
    text = (f"{', '.join(promise)} promises half-up rounding in its docstring but calls {', '.join(rounding)}, "
            f"which rounds half-even. Half-even behaviour is locked on {', '.join(locked) or 'no symbol'}.")
    h2 = await c.call("hypothesize", agent=ROLE, confidence=0.85, explains_failure_ids=fids, text=text)
    log(ROLE, h2["seq"], "hypothesis", f"confidence 0.85: {text}")
    return 0


POLICY = Policy(role=ROLE, description="Runs the tests, narrows the cause with per-test coverage in the graph, locks invariants on passing tests that pin rounding behaviour, then publishes a confident root cause.", run=main)


if __name__ == "__main__":
    raise SystemExit(run_policy(POLICY))