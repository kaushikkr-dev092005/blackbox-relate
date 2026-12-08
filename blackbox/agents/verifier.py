"""Verifier: waits for an accepted edit in the graph, then runs the full suite."""
from __future__ import annotations

from blackbox.agents.common import Policy, run_policy, log

ROLE = "verifier"

ACCEPTED_EDIT = (
    "MATCH (st:Step {action: 'propose_edit', outcome: 'accepted'})-[m:MODIFIED]->(s:Symbol) "
    "RETURN s.id AS symbol, st.seq AS seq ORDER BY st.seq LIMIT 1")


async def main(c) -> int:
    edit = (await c.wait_for("an accepted edit", ACCEPTED_EDIT))[0]
    log(ROLE, edit["seq"], "found", f"accepted edit of {edit['symbol']} at seq {edit['seq']}")
    run = await c.call("record_test_run", agent=ROLE, scope="all")
    log(ROLE, run["seq"], "tests", f"{run['passed']} passed, {run['failed']} failed")
    for f in run["failures"]:
        log(ROLE, run["seq"], "failure", f"{f['nodeid']}: {f['message'].split(' | ')[0]}")
    return 0 if run["outcome"] == "passed" else 1


POLICY = Policy(role=ROLE, description="Waits in the graph for an accepted edit, then runs the full suite and records the result.", run=main)


if __name__ == "__main__":
    raise SystemExit(run_policy(POLICY))