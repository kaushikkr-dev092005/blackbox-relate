"""Patcher: waits (in the graph) for a confident root cause, tries the obvious fix, adapts when the guard rejects it."""
from __future__ import annotations

import re

from blackbox.agents.common import Policy, run_policy, log, think

ROLE = "patcher"

CONFIDENT_ROOT_CAUSE = (
    "MATCH (rc:RootCause) WHERE rc.confidence >= 0.7 "
    "RETURN rc.id AS id, rc.text AS text, rc.confidence AS conf ORDER BY rc.seq DESC LIMIT 1")
EXPLAINED_TESTS = (
    "MATCH (:RootCause {id: $rc})-[:EXPLAINS]->(:TestFailure)-[:FAILURE_OF]->(t:TestCase) RETURN DISTINCT t.id AS id")
COMMON_COVERAGE = (
    "MATCH (t:TestCase)-[:COVERS]->(s:Symbol) WHERE t.id IN $tests "
    "WITH s, count(DISTINCT t) AS n WHERE n = $count RETURN s.id AS id ORDER BY id")
SAME_SHAPE_SIBLING = (
    "MATCH (h:Symbol {id: $helper}) MATCH (alt:Symbol) "
    "WHERE alt.file = h.file AND alt.id <> h.id AND alt.qname CONTAINS 'half_up' "
    "AND split(alt.signature, '(')[1] = split(h.signature, '(')[1] RETURN alt.id AS id")


def short(symbol_id: str) -> str:
    return symbol_id.rsplit(".", 1)[-1]


async def main(c) -> int:
    rc = (await c.wait_for("a root cause with confidence >= 0.7", CONFIDENT_ROOT_CAUSE))[0]
    log(ROLE, c.head_seq, "found", f"root cause {rc['id']} (confidence {rc['conf']})")
    tests = [r["id"] for r in await c.read(EXPLAINED_TESTS, rc=rc["id"])]
    cands = [r["id"] for r in await c.read(COMMON_COVERAGE, tests=tests, count=len(tests))]
    sources = {s: await c.call("get_source", symbol_id=s) for s in cands}
    ins = await c.call("record_inspection", agent=ROLE, symbol_ids=cands, note="reading candidate fix locations")
    log(ROLE, ins["seq"], "inspect", ", ".join(cands))
    await think()

    # Strategy 1, the obvious one: change the rounding mode where it is set, in the shared helper.
    helper = next(s for s, v in sources.items() if "ROUND_HALF_EVEN" in v["source"])
    log(ROLE, c.head_seq, "plan", f"obvious fix: set the rounding mode in the shared helper {helper}")
    r = await c.call("propose_edit", agent=ROLE, symbol_id=helper, rationale="use half-up rounding",
                     new_source=sources[helper]["source"].replace("ROUND_HALF_EVEN", "ROUND_HALF_UP"),
                     base_seq=sources[helper]["head_seq"])
    log(ROLE, r["seq"], "REJECTED" if not r["accepted"] else "accepted", r["message"])
    if r["accepted"]:
        return 0
    await think()

    # Strategy 2: the guard named what the helper's callers need. Leave the helper alone and fix the call site.
    sibling = (await c.read(SAME_SHAPE_SIBLING, helper=helper))
    if not sibling:
        raise RuntimeError("no half-up sibling of the helper found")
    alt = sibling[0]["id"]
    site = next(s for s, v in sources.items() if s != helper and re.search(rf"\b{short(helper)}\(", v["source"]))
    log(ROLE, c.head_seq, "plan", f"leave {helper} alone; at the call site {site}, call {alt} instead")
    fresh = await c.call("get_source", symbol_id=site)
    new = re.sub(rf"\b{short(helper)}\(", f"{short(alt)}(", fresh["source"])
    r = await c.call("propose_edit", agent=ROLE, symbol_id=site, rationale=f"call {short(alt)} at the call site",
                     new_source=new, base_seq=fresh["head_seq"])
    log(ROLE, r["seq"], "accepted" if r["accepted"] else "REJECTED", r["message"])
    return 0 if r["accepted"] else 1


POLICY = Policy(role=ROLE, description="Waits in the graph for a root cause with confidence >= 0.7, tries the obvious fix in the shared helper, and moves to the call site when the guard rejects it.", run=main)


if __name__ == "__main__":
    raise SystemExit(run_policy(POLICY))