"""The incident behind the opening demo: which edit erased a colleague's change, and what each recorded decision would have changed.

`CHOICES` lists the four decisions a reviewer can pick. It holds NO outcomes: which tests fail, which flip, how many events were
re-executed and which file lines differ are all answered by the Cypher statements below, run against the store. The same text is
exported to `viewer/data/incident.json` and run by the browser in Relate WASM, and `summarise` runs it through the Python driver, so
the page, the CLI and the tests read one source.

The forks and replays named here are produced by `scripts/build_trace_store.py` (and by `blackbox reproduce`) with the usual
operations: fork, intervene, taint, replay. Nothing in this module executes a scenario.
"""
from __future__ import annotations

from blackbox.trace import hazards

RUN = "planted"

# (fork name, the last event before the first intervened step, steps marked wrong). Used by the store build and by `reproduce`.
COUNTERFACTUALS = {
    "ada": ("fix-race", 37, ["ada.r_li"]),
    "cy": ("fix-hallucination", 20, ["cy.plan"]),
    "both": ("fix-both", 20, ["ada.r_li", "cy.plan"]),
}

CHOICES = [
    {"id": "original", "title": "Original recording", "run": RUN, "fork": None, "replay": None, "steps": [],
     "decision": "Change nothing. This is what the three agents did."},
    {"id": "ada", "title": "Refresh Ada's read", "run": RUN, "fork": "fix-race", "replay": "fix-race-replay", "steps": ["ada.r_li"],
     "decision": "Ada's read of ledger/lineitem.py is marked wrong, so she reads the file again just before she edits it."},
    {"id": "cy", "title": "Correct Cy's helper call", "run": RUN, "fork": "fix-hallucination", "replay": "fix-hallucination-replay",
     "steps": ["cy.plan"],
     "decision": "Cy's plan is marked wrong, so the report code calls a helper that exists instead of the one it invented."},
    {"id": "both", "title": "Apply both corrections", "run": RUN, "fork": "fix-both", "replay": "fix-both-replay",
     "steps": ["ada.r_li", "cy.plan"], "decision": "Both decisions above, replayed together."},
]

# Controls: the same rule applied to small recorded edit logs (examples/), stored as runs beside the incident.
CONTROLS = {
    "lost": {"run": "config-lost", "source": "examples/config-race.json",
             "title": "Real loss", "note": "Release wrote from an old read and its bytes dropped Ops' change."},
    "kept": {"run": "config-kept", "source": "examples/config-race-kept.json",
             "title": "Preserved change", "note": "Same old read, same order of events, but the bytes written keep Ops' change."},
    "withheld": {"run": "config-withheld", "source": "examples/config-race-withheld.json",
                 "title": "Evidence withheld", "note": "The loss is real, but the write does not say which version it was based on."},
}

FINAL_RESULTS = """
MATCH (e:Event {run: $run, kind: 'test_run'}) WITH e ORDER BY e.seq DESC LIMIT 1
MATCH (e)-[t:TRIGGERED]->(x:Test)
RETURN e.seq AS run_seq, x.nodeid AS test, t.result AS result ORDER BY test"""

# The one-line failure messages of the final test run (the payload of its test_run event is JSON: passed count, failed map).
FINAL_PAYLOAD = """
MATCH (e:Event {run: $run, kind: 'test_run'}) WITH e ORDER BY e.seq DESC LIMIT 1
RETURN e.seq AS seq, e.payload AS payload"""

# One row: the replay's own counters and the number of events in the run it was derived from (the denominator).
COUNTS = """
MATCH (r:Run {id: $replay}) MATCH (o:Run {id: r.root})
RETURN o.id AS original_run, o.events AS original, r.events AS replay, r.reexecuted AS rerun, r.reused AS reused,
       r.inserted AS inserted, o.events - r.reexecuted - r.reused AS removed"""

# The events of the intervened step, in the original run: the first is the decision itself.
INTERVENED = """
MATCH (e:Event {run: $run, step: $step}) RETURN e.seq AS seq, e.kind AS kind, e.agent AS agent, e.name AS name, e.ekey AS ekey,
       e.payload AS payload ORDER BY seq"""

# The same step in the replay: what the corrected decision looked like. Inserted refresh steps have their own keys.
INTERVENED_IN_REPLAY = """
MATCH (e:Event {run: $replay}) WHERE e.ekey IN $ekeys OR e.step IN $inserted
RETURN e.seq AS seq, e.kind AS kind, e.agent AS agent, e.name AS name, e.ekey AS ekey, e.payload AS payload ORDER BY seq"""

# The dependency path from the decision to the final test run it influenced (reachability by shortest path, as in blame).
DEPENDENCY_PATH = """
MATCH (c:Event {run: $run, seq: $seq}), (t:Event {run: $run, seq: $final})
MATCH p = SHORTEST 1 (t)-[:DERIVED_FROM]->+(c)
RETURN length(p) AS hops, [x IN nodes(p) | x.seq] AS seqs, [x IN nodes(p) | x.agent + ' ' + x.kind + ' ' + x.name] AS labels,
       [r IN relationships(p) | r.rule] AS rules"""

# Final version of every file in a run, with its writer: the original/replay file diff is computed from these.
FINAL_FILES = """
MATCH (v:FileVersion {run: $run}) WHERE NOT EXISTS { MATCH (n:FileVersion)-[:SUPERSEDES]->(v) }
OPTIONAL MATCH (w:Event)-[:WROTE]->(v)
RETURN v.path AS path, v.version_no AS version_no, v.content AS content, v.content_hash AS hash, w.seq AS writer_seq
ORDER BY path"""

# The edit that erased a change: for every supported loss, the version it replaced and the one it wrote, with their writers.
LOSS_VERSIONS = """
MATCH (ed:Event {run: $run})-[c:CLOBBERED]->(w:Event {run: $run})
MATCH (ed)-[:WROTE]->(after:FileVersion)-[:SUPERSEDES]->(head:FileVersion)
MATCH (w)-[:WROTE]->(change:FileVersion)-[:SUPERSEDES]->(before:FileVersion)
RETURN ed.seq AS write_seq, ed.agent AS writer, w.seq AS lost_event, w.agent AS other_agent, change.path AS path,
       before.content AS before, change.content AS change, after.content AS after, before.version_no AS before_no,
       change.version_no AS change_no, after.version_no AS after_no, c.effect AS effect, c.end_state AS end_state, c.affected AS affected"""

QUERIES = {"final_results": FINAL_RESULTS, "final_payload": FINAL_PAYLOAD, "stale_reads": hazards.STALE_READS, "clobbers": hazards.CLOBBERS,
           "assessments": hazards.ASSESSMENTS, "counts": COUNTS, "intervened": INTERVENED, "intervened_in_replay": INTERVENED_IN_REPLAY,
           "dependency_path": DEPENDENCY_PATH, "final_files": FINAL_FILES, "loss_versions": LOSS_VERSIONS}


def rows(conn, cypher: str, **params) -> list[dict]:
    return [r.data() for r in conn.execute(cypher, params).fetchall()]


def check_counts(c: dict) -> dict:
    """The accounting identities of an incremental replay. Raises if they do not hold, so a wrong denominator cannot be displayed.

    rerun + reused + removed = the original run's events; rerun + reused + inserted = the replay's events."""
    if c["rerun"] + c["reused"] + c["removed"] != c["original"]:
        raise ValueError(f"replay accounting broken: {c['rerun']} + {c['reused']} + {c['removed']} != {c['original']} original events")
    if c["rerun"] + c["reused"] + c["inserted"] != c["replay"]:
        raise ValueError(f"replay accounting broken: {c['rerun']} + {c['reused']} + {c['inserted']} != {c['replay']} replay events")
    return c


def summarise(conn, choice: dict) -> dict:
    """What the store says about one choice. The page and `blackbox reproduce` show exactly these fields."""
    run = choice["replay"] or choice["run"]
    results = rows(conn, FINAL_RESULTS, run=run)
    failing = sorted(r["test"] for r in results if r["result"] == "fail")
    out = {"id": choice["id"], "run": run, "tests": len(results), "failing": failing, "failures": len(failing)}
    if choice["replay"]:
        base = {r["test"]: r["result"] for r in rows(conn, FINAL_RESULTS, run=choice["run"])}
        out["flips"] = [{"test": r["test"], "before": base[r["test"]], "after": r["result"]} for r in results
                        if r["test"] in base and base[r["test"]] != r["result"]]
        out["counts"] = check_counts(rows(conn, COUNTS, replay=choice["replay"])[0])
    return out
