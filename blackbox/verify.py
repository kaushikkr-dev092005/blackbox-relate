"""`python -m blackbox verify`: assert facts about a recorded store. Exits non-zero on any failure."""
from __future__ import annotations

from pathlib import Path

from blackbox import queries
from blackbox.export import replay_check
from blackbox.store import StoreLocked, open_store, rows


def run_verify(store: str | Path, quiet: bool = False) -> int:
    results: list[tuple[bool, str]] = []

    def check(ok: bool, msg: str) -> None:
        results.append((bool(ok), msg))
        if not quiet:
            print(("PASS  " if ok else "FAIL  ") + msg)

    try:
        conn = open_store(store, read_only=True)
    except StoreLocked as exc:
        print(f"error: {exc}")
        return 5
    try:
        steps = rows(conn.execute("MATCH (a:Agent)-[:EXECUTED]->(s:Step) RETURN a.id AS agent, s.seq AS seq ORDER BY seq"))
        agents = {s["agent"] for s in steps}
        seqs = [s["seq"] for s in steps]
        check(len(agents) >= 3, f"at least 3 agents wrote steps ({', '.join(sorted(agents))})")
        check(bool(seqs) and seqs == list(range(1, len(seqs) + 1)), f"seq is gapless and strictly increasing (1..{len(seqs)})")

        breach = rows(conn.execute(
            "MATCH (s:Step {action: 'propose_edit', outcome: 'rejected'})-[b:BLOCKED_BY {kind: 'INVARIANT_BREACH'}]->(i:Invariant) "
            "RETURN s.seq AS seq, b.path AS path, size(b.path) AS n, b.failing_test AS test"))
        check(bool(breach) and all(b["n"] >= 2 for b in breach),
              f"an INVARIANT_BREACH rejection exists with a non-empty path ({len(breach)} blocking edge(s))")
        leaked = rows(conn.execute(
            "MATCH (s:Step {outcome: 'rejected'})-[m:MODIFIED]->(y:Symbol) RETURN s.seq AS seq"))
        check(not leaked, "no rejected edit appears as MODIFIED")

        runs = rows(conn.execute("MATCH (st:Step)-[:RAN]->(t:TestRun) RETURN st.outcome AS outcome, t.seq AS seq, t.failed AS failed, t.passed AS passed ORDER BY seq"))
        check(len(runs) >= 2 and runs[0]["failed"] >= 3, f"the first test run had at least 3 failures ({runs[0]['failed'] if runs else '-'})")
        check(len(runs) >= 2 and runs[-1]["outcome"] == "passed" and runs[-1]["passed"] > 0 and runs[-1]["failed"] == 0, f"the final test run has zero failures ({runs[-1]['passed'] if runs else '-'} passed)")

        q2 = queries.run_preset(conn, "Q2")
        check(len(q2) >= 1, f"Q2 (cross-agent flagship) returns at least one row ({len(q2)})")
        q3 = queries.run_preset(conn, "Q3")
        check(bool(q3) and q3[0]["path_length"] >= 3, f"Q3 (root-cause chain) returns a path of length >= 3 "
                                                      f"({q3[0]['path_length'] if q3 else 0})")
        q4 = queries.run_preset(conn, "Q4")
        check(len(q4) >= 1, f"Q4 (hybrid recall) returns at least one incident ({len(q4)})")
        synthetic = rows(conn.execute("MATCH (h:HistoricalIncident) WHERE h.synthetic IS NULL OR h.synthetic <> true "
                                      "RETURN count(h) AS c"))[0]["c"]
        check(synthetic == 0, "every HistoricalIncident is labelled synthetic")
        check(len(queries.run_preset(conn, "Q1")) >= 1 and len(queries.run_preset(conn, "Q5")) >= 1,
              "Q1 and Q5 return rows")
    finally:
        conn.close()

    rc = replay_check(store)
    check(rc["counts_equal"] and rc["checksum_equal"],
          f"export -> replay into :memory: reproduces counts ({rc['counts']['nodes']} nodes, "
          f"{rc['counts']['relationships']} relationships) and checksum {rc['checksum'][:12]}...")
    failed = [m for ok, m in results if not ok]
    if not quiet:
        print(f"\nverify: {len(results) - len(failed)}/{len(results)} checks passed")
    return 0 if not failed else 1