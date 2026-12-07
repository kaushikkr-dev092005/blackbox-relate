"""Waste: how much of a run's work did not contribute to its final outcome, per agent, using only recorded fields.

Definitions (all by Cypher over the causal graph; the rule for each event is shown by `--explain`):

  contributing  an event in the data-flow ancestor cone of the final commit, or of the write that produced the FINAL version of
                a file. "Data flow" means DERIVED_FROM edges whose rule is consumes, call, result, dataflow or version. The
                coarse `workspace` edge ("a test ran in a tree containing this write") and the `supersedes` ordering edge are
                NOT followed: with them almost everything is upstream of the final commit and the metric says nothing.
  no_op         work that changed nothing: a file write whose content equals the version it replaced, and a test run on a tree
                identical to the same agent's previous run when that happens in a streak of at least MIN_STREAK identical runs
                (a retry loop). A single confirmation re-run before a commit is NOT waste, and the clean control run has one.
                The summary the agent writes after a no-op test run is also no-op: it reports a result nothing could change.
  reverted      a file write whose version was clobbered: another agent overwrote it from a stale read (the STALE_READ hazard),
                and the events of its step. One definition of "lost" across blame, hazards and waste.
  unused        any other event outside the contributing set.

Only fields the recorder actually measures are summed: event count, tool calls, wall time (`duration_ms`, measured on file
operations and test runs; messages and tool calls have none, so it is NOT a model-time or cost figure) and payload bytes.
Tokens and dollars are not recorded (the agents are scripted) and are never reported.
"""
from __future__ import annotations

DATA_FLOW = "['consumes', 'call', 'result', 'dataflow', 'version']"

# events that produced the final version of each file
FINAL_WRITERS = """
MATCH (v:FileVersion {run: $run}) WHERE v.version_no > 0 AND NOT EXISTS { MATCH (n:FileVersion)-[:SUPERSEDES]->(v) }
MATCH (w:Event)-[:WROTE]->(v) RETURN DISTINCT w.seq AS seq"""

CONTRIBUTING = f"""
MATCH (root:Event {{run: $run}}) WHERE root.seq IN $roots
MATCH p = SHORTEST 1 (root)((x)-[d:DERIVED_FROM]->(y) WHERE d.rule IN {DATA_FLOW}){{0,80}}(a:Event)
RETURN DISTINCT a.seq AS seq"""

MIN_STREAK = 3

# a write whose content equals the version it replaced
NO_OP_WRITES = """
MATCH (w:Event {run: $run, kind: 'file_write'})-[:WROTE]->(v:FileVersion)-[:SUPERSEDES]->(o:FileVersion)
WHERE v.content_hash = o.content_hash RETURN DISTINCT w.step AS step"""

# Redundant test runs: the same agent re-running the tests on a tree identical to an earlier run of theirs, at least MIN_STREAK
# times in total. The first run of the group is the real one; the rest are redundant. Grouped by (agent, workspace digest), which
# is recorded in each test_run's payload. A single confirmation re-run (two runs) stays below the threshold.
REDUNDANT_TESTS = """
MATCH (e:Event {run: $run, kind: 'test_run'})
WITH e.agent AS agent, e.workspace AS tree, e
WITH agent, tree, collect(e) AS runs WHERE size(runs) >= $min
UNWIND runs[1..] AS r
RETURN DISTINCT r.step AS step"""

# reverted: the version this write produced was clobbered (see hazards.STALE_READS): another agent overwrote it from a stale read
REVERTED_STEPS = """
MATCH (:Event {run: $run})-[c:CLOBBERED]->(lostw:Event)
RETURN DISTINCT lostw.step AS step"""

EVENTS = """
MATCH (e:Event {run: $run})
RETURN e.seq AS seq, e.step AS step, e.agent AS agent, e.kind AS kind, e.name AS name, coalesce(e.duration_ms, 0.0) AS duration_ms,
       e.payload_bytes AS bytes ORDER BY seq"""


def _no_op_reason(step: str, writes: set[str], tests: set[str]) -> str:
    if step in writes:
        return "its file write left the content unchanged (identical to the version it replaced)"
    if step in tests:
        return f"it re-ran the tests on a tree identical to the agent's previous run, in a streak of at least {MIN_STREAK} (a retry loop)"
    return "it only reports the result of a no-op test run"


def analyse(conn, run: str) -> dict:
    rows = lambda q, p=None: [r.data() for r in conn.execute(q, p or {"run": run}).fetchall()]  # noqa: E731
    commits = [r["seq"] for r in rows("MATCH (e:Event {run: $run, kind: 'commit'}) RETURN e.seq AS seq ORDER BY seq DESC LIMIT 1")]
    final_writers = [r["seq"] for r in rows(FINAL_WRITERS)]
    roots = sorted(set(commits + final_writers))
    cone = {r["seq"] for r in rows(CONTRIBUTING, {"run": run, "roots": roots})}
    events = rows(EVENTS)
    # A step is one action (a call, its effect and its result). It contributed if any of its events is in the cone.
    cone_steps = {e["step"] for e in events if e["seq"] in cone}
    noop_writes = {r["step"] for r in rows(NO_OP_WRITES)}
    noop_tests = {r["step"] for r in rows(REDUNDANT_TESTS, {"run": run, "min": MIN_STREAK})}
    no_op = noop_writes | noop_tests
    no_op |= {s[:-2] + "_sum" for s in noop_tests if s.endswith("_t")}   # the agent's summary of a result that cannot have changed
    from blackbox.trace import hazards
    lost_writes = {f"{run}:{s['overwritten_at']}" for s in hazards.find(conn, run)["stale_reads"]}   # one definition of "lost"
    lost_steps = {r["step"] for r in rows("MATCH (e:Event {run: $run}) WHERE e.id IN $ids RETURN DISTINCT e.step AS step", {"run": run, "ids": sorted(lost_writes)})}
    reverted = (lost_steps | {r["step"] for r in rows(REVERTED_STEPS)}) - no_op
    out = []
    for e in events:
        if e["step"] in no_op:
            cls, why = "no_op", _no_op_reason(e["step"], noop_writes, noop_tests)
        elif e["step"] in reverted:
            cls, why = "reverted", "its file write was overwritten by another agent from a stale read, so its change did not survive"
        elif e["step"] in cone_steps:
            cls, why = "contributing", "its step is in the data-flow ancestor cone of the final commit or of a final file version"
        elif e["step"] in reverted:
            cls, why = "reverted", "its file write was replaced by another agent's write that did not keep its change"
        else:
            cls, why = "unused", "not an ancestor of the final commit or of any final file version by data flow"
        out.append({**e, "class": cls, "why": why})
    return {"run": run, "roots": roots, "events": out, "total": len(out)}


def materialise(conn, run: str, res: dict | None = None) -> dict:
    """Write each event's waste class onto the event (`e.waste`), so the viewer can aggregate it with plain Cypher.

    The classification is exactly `analyse`'s; this only stores it. Run inside the caller's transaction. Idempotent.
    """
    res = res or analyse(conn, run)
    for cls in ("contributing", "no_op", "reverted", "unused"):
        seqs = [e["seq"] for e in res["events"] if e["class"] == cls]
        conn.execute("MATCH (e:Event {run: $run}) WHERE e.seq IN $seqs SET e.waste = $cls", {"run": run, "seqs": seqs, "cls": cls})
    return res


def summarise(res: dict) -> dict:
    by_agent: dict[str, dict] = {}
    totals = {"events": 0, "tool_calls": 0, "duration_ms": 0.0, "bytes": 0}
    for e in res["events"]:
        a = by_agent.setdefault(e["agent"], {c: {"events": 0, "tool_calls": 0, "duration_ms": 0.0, "bytes": 0}
                                               for c in ("contributing", "no_op", "reverted", "unused")})
        cell = a[e["class"]]
        cell["events"] += 1
        cell["tool_calls"] += 1 if e["kind"] == "tool_call" else 0
        cell["duration_ms"] = round(cell["duration_ms"] + e["duration_ms"], 3)
        cell["bytes"] += e["bytes"] or 0
        totals["events"] += 1
        totals["tool_calls"] += 1 if e["kind"] == "tool_call" else 0
        totals["duration_ms"] = round(totals["duration_ms"] + e["duration_ms"], 3)
        totals["bytes"] += e["bytes"] or 0
    waste = {"events": 0, "tool_calls": 0, "duration_ms": 0.0, "bytes": 0}
    for a in by_agent.values():
        for cls in ("no_op", "reverted", "unused"):
            for k in waste:
                waste[k] = round(waste[k] + a[cls][k], 3)
    share = {k: (round(100.0 * waste[k] / totals[k], 1) if totals[k] else 0.0) for k in waste}
    noop = {k: sum(a["no_op"][k] for a in by_agent.values()) for k in waste}
    reverted = {k: sum(a["reverted"][k] for a in by_agent.values()) for k in waste}
    unused = {k: sum(a["unused"][k] for a in by_agent.values()) for k in waste}
    return {"run": res["run"], "totals": totals, "waste": waste, "waste_pct": share, "by_agent": by_agent,
            "no_op": noop, "reverted": reverted, "unused": unused,
            "no_op_pct": {k: round(100.0 * noop[k] / totals[k], 1) if totals[k] else 0.0 for k in noop}}


def render(summary: dict, res: dict, explain: bool = False) -> str:
    s, t, w = summary, summary["totals"], summary["waste"]
    n, r, u = s["no_op"], s["reverted"], s["unused"]
    lines = [f"WASTE  run={s['run']}",
             f"  NO-OP (objectively wasted: unchanged writes and repeated identical test runs): {n['events']} of {t['events']} events "
             f"({s['no_op_pct']['events']}%), {n['tool_calls']} of {t['tool_calls']} tool calls, {n['duration_ms']:.0f} of "
             f"{t['duration_ms']:.0f} ms of measured wall time ({s['no_op_pct']['duration_ms']}%)",
             f"  REVERTED (changes another agent's write discarded): {r['events']} events",
             f"  UNUSED (not upstream of the final outcome by data flow; may be legitimate verification, so a baseline, not a verdict): "
             f"{u['events']} events",
             "  (tokens and cost are not recorded: the agents are scripted; wall time covers file operations and test runs only)", "",
             f"  {'agent':<6} {'events':>7} {'wasted':>7} {'%':>6}   {'no-op':>6} {'reverted':>9} {'unused':>7}   {'wasted ms':>10}"]
    for agent, a in sorted(s["by_agent"].items()):
        ev = sum(a[c]["events"] for c in a)
        wv = sum(a[c]["events"] for c in ("no_op", "reverted", "unused"))
        wms = sum(a[c]["duration_ms"] for c in ("no_op", "reverted", "unused"))
        lines.append(f"  {agent:<6} {ev:>7} {wv:>7} {100.0 * wv / ev:>5.1f}%   {a['no_op']['events']:>6} {a['reverted']['events']:>9} "
                     f"{a['unused']['events']:>7}   {wms:>10.0f}")
    if explain:
        lines += ["", "  Why each non-contributing event was excluded:"]
        groups: dict[tuple, list[int]] = {}
        for e in res["events"]:
            if e["class"] != "contributing":
                groups.setdefault((e["agent"], e["step"], e["class"], e["why"]), []).append(e["seq"])
        for (agent, step, cls, why), seqs in sorted(groups.items(), key=lambda kv: kv[1][0]):
            lines.append(f"    {cls:<8} {step:<14} events {', '.join('#' + str(x) for x in seqs)}: {why}")
    return "\n".join(lines)
