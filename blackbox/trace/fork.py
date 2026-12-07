"""Fork, intervene, taint: counterfactual runs as copies of a run inside the store, with lineage in the graph.

A fork is a full copy of the parent run's events, versions and edges under a new run id (`<fork>:<seq>` ids), plus
`(fork:Run)-[:FORKED_FROM {at_seq}]->(parent:Run)`. Events at or before `at_seq` are *frozen*: the history the fork shares
with its parent. An intervention marks one event as wrong or overrides a field of its step. `taint` then marks the
descendant cone of the intervention, by Cypher over `DERIVED_FROM`, and only those events are re-executed by
`replay` (blackbox/trace/replay.py).
"""
from __future__ import annotations

import json

from blackbox.trace.model import ensure_schema

TAINT_CONE = """
MATCH (s:Event {run: $run, step: $step})
MATCH p = SHORTEST 1 (s)<-[:DERIVED_FROM]-+(d:Event)
RETURN DISTINCT d.step AS step"""

STEPS_OF = "MATCH (e:Event {run: $run}) RETURN e.step AS step, count(e) AS events ORDER BY min(e.seq)"


def _clone_rows(conn, query: str, params: dict) -> list[dict]:
    return [r.data() for r in conn.execute(query, params).fetchall()]


def fork_run(conn, parent: str, name: str, at_seq: int) -> dict:
    """Copy `parent` into a new run `name`. Everything in one transaction owned by the caller."""
    ensure_schema(conn)
    if conn.execute("MATCH (r:Run {id: $r}) RETURN count(r) AS n", {"r": name}).single()["n"]:
        raise ValueError(f"run {name!r} already exists")
    src = conn.execute("MATCH (r:Run {id: $r}) RETURN r.events AS events, r.scenario AS scenario, r.head_hash AS head", {"r": parent}).single()
    if src is None:
        raise LookupError(f"no run {parent!r}")
    if not 0 <= at_seq <= src["events"]:
        raise ValueError(f"--at must be between 0 and {src['events']}")
    conn.execute("CREATE (:Run {id: $id, kind: 'fork', scenario: $sc, description: $d, events: $n, head_hash: $head, parent: $parent, at_seq: $at})",
                 {"id": name, "sc": src["scenario"], "d": f"fork of {parent} at event {at_seq}", "n": src["events"], "head": src["head"],
                  "parent": parent, "at": at_seq})
    conn.execute("MATCH (a:Run {id: $a}), (b:Run {id: $b}) CREATE (a)-[:FORKED_FROM {at_seq: $s}]->(b)", {"a": name, "b": parent, "s": at_seq})

    def remap(prop: str, var: str = "x") -> str:
        return f"$new + substring({var}.{prop}, size($old))"

    p = {"old": parent, "new": name}
    conn.execute("MATCH (a:Agent) WHERE a.id STARTS WITH $old + ':' CREATE (:Agent {id: $new + substring(a.id, size($old))})", p)
    # properties are copied explicitly: Cypher cannot copy a node's map and change its id in one step on this version
    conn.execute(
        "MATCH (e:Event {run: $old}) CREATE (:Event {id: $new + substring(e.id, size($old)), run: $new, seq: e.seq, kind: e.kind, "
        "agent: e.agent, step: e.step, ekey: e.ekey, name: e.name, status: e.status, payload: e.payload, payload_hash: e.payload_hash, "
        "input_hash: e.input_hash, payload_bytes: e.payload_bytes, ts: e.ts, hash: e.hash, prev_hash: e.prev_hash, "
        "duration_ms: e.duration_ms, attempt: e.attempt, call_hash: e.call_hash, tests: e.tests, workspace: e.workspace, "
        "frozen: e.seq <= $at, tainted: false, reused: true})", {**p, "at": at_seq})
    conn.execute("MATCH (f:File {run: $old}) CREATE (:File {id: $new + substring(f.id, size($old)), path: f.path, run: $new})", p)
    conn.execute("MATCH (v:FileVersion {run: $old}) CREATE (:FileVersion {id: $new + substring(v.id, size($old)), run: $new, path: v.path, "
                 "version_no: v.version_no, content: v.content, content_hash: v.content_hash})", p)
    conn.execute("MATCH (t:Test {run: $old}) CREATE (:Test {id: $new + substring(t.id, size($old)), nodeid: t.nodeid, run: $new})", p)
    # relationships between copied nodes, one statement per relationship type (types cannot be parameters)
    for rel, props, a_label, b_label in [("HAS_EVENT", "", "Run", "Event"), ("NEXT", "", "Event", "Event"),
                                         ("DERIVED_FROM", "rule: r.rule, structural: r.structural", "Event", "Event"),
                                         ("READ", "", "Event", "FileVersion"), ("WROTE", "", "Event", "FileVersion"),
                                         ("SUPERSEDES", "", "FileVersion", "FileVersion"), ("HAS_VERSION", "", "File", "FileVersion"),
                                         ("TRIGGERED", "result: r.result", "Event", "Test"), ("PERFORMED", "", "Agent", "Event")]:
        a_key = "a.id" if a_label != "Run" else "a.id"
        a_filter = "a.id STARTS WITH $old + ':'" if a_label in ("Agent", "File") else ("a.run = $old" if a_label != "Run" else "a.id = $old")
        b_filter = "b.run = $old"
        body = f" {{{props}}}" if props else ""
        a_new = "$new" if a_label == "Run" else "$new + substring(a.id, size($old))"
        conn.execute(f"MATCH (a:{a_label})-[r:{rel}]->(b:{b_label}) WHERE {a_filter} AND {b_filter} "
                     f"MATCH (na:{a_label} {{id: {a_new}}}), (nb:{b_label} {{id: $new + substring(b.id, size($old))}}) "
                     f"CREATE (na)-[:{rel}{body}]->(nb)", p)
    head = rechain(conn, name)
    conn.execute("MATCH (r:Run {id: $r}) SET r.head_hash = $h", {"r": name, "h": head})
    return {"fork": name, "parent": parent, "at_seq": at_seq, "events": src["events"], "frozen": at_seq, "head_hash": head}


def rechain(conn, run: str) -> str:
    """Recompute the hash chain of `run` under its own id. The hash covers the run id, so a copied event cannot keep its parent's hash."""
    from blackbox.trace.model import GENESIS, chain_hash
    from blackbox.trace.verify import EVENTS

    rules = {}
    for r in conn.execute("MATCH (a:Event {run: $run})-[d:DERIVED_FROM]->(b:Event) RETURN a.seq AS a, b.seq AS b", {"run": run}).fetchall():
        d = r.data()
        rules.setdefault(d["a"], []).append(d["b"])
    prev, updates = GENESIS, []
    for r in (x.data() for x in conn.execute(EVENTS, {"run": run}).fetchall()):
        core = {"run": run, "seq": r["seq"], "kind": r["kind"], "agent": r["agent"], "step": r["step"], "ekey": r["ekey"], "name": r["name"],
                "status": r["status"], "payload_hash": r["payload_hash"], "parents": sorted(rules.get(r["seq"], [])),
                "reads": sorted(v[len(run) + 1:] for v in r["reads"]), "wrote": r["wrote"][len(run) + 1:] if r["wrote"] else None}
        h = chain_hash(core, prev)
        updates.append({"s": r["seq"], "prev": prev, "h": h})
        prev = h
    conn.execute("UNWIND $u AS u MATCH (e:Event {run: $run, seq: u.s}) SET e.prev_hash = u.prev, e.hash = u.h", {"u": updates, "run": run})
    return prev


def intervene(conn, run: str, event: str, *, mark_wrong: bool = False, set_fields: dict | None = None) -> dict:
    """Record an intervention on the step that produced `event` (a seq or `step:<id>`)."""
    row = conn.execute("MATCH (e:Event {run: $run, seq: $seq}) RETURN e.step AS step, e.seq AS seq, e.kind AS kind", {"run": run, "seq": int(event)}).single() \
        if str(event).isdigit() else \
        conn.execute("MATCH (e:Event {run: $run, step: $step}) RETURN e.step AS step, min(e.seq) AS seq, head(collect(e.kind)) AS kind",
                     {"run": run, "step": str(event).removeprefix("step:")}).single()
    if row is None or row["step"] is None:
        raise LookupError(f"no event {event!r} in run {run!r}")
    fork = conn.execute("MATCH (r:Run {id: $r}) RETURN r.at_seq AS at, r.kind AS kind", {"r": run}).single()
    if fork["kind"] != "fork":
        raise ValueError(f"{run!r} is not a fork; interventions are only recorded on forks")
    if row["seq"] <= fork["at"]:
        raise ValueError(f"event #{row['seq']} is at or before the fork point (#{fork['at']}); that history is frozen. Fork earlier.")
    if not mark_wrong and not set_fields:
        raise ValueError("nothing to do: pass mark_wrong or set_fields")
    current = conn.execute("MATCH (r:Run {id: $r}) RETURN r.interventions AS i", {"r": run}).single()["i"]
    items = [i for i in (json.loads(current) if current else []) if i["step"] != row["step"]]   # re-intervening on a step replaces it
    items.append({"step": row["step"], "event": row["seq"], "mark_wrong": bool(mark_wrong), "set": set_fields or {}})
    conn.execute("MATCH (r:Run {id: $r}) SET r.interventions = $i", {"r": run, "i": json.dumps(sorted(items, key=lambda x: x["event"]))})
    return {"run": run, "step": row["step"], "event": row["seq"], "mark_wrong": bool(mark_wrong), "set": set_fields or {},
            "interventions": len(items)}


def taint(conn, run: str) -> dict:
    """Mark the descendant cone of the intervention. Returns counts. Idempotent."""
    r = conn.execute("MATCH (r:Run {id: $r}) RETURN r.interventions AS items, r.at_seq AS at", {"r": run}).single()
    if r is None or not r["items"]:
        raise ValueError(f"fork {run!r} has no intervention; run `intervene` first")
    conn.execute("MATCH (e:Event {run: $run}) SET e.tainted = false", {"run": run})
    roots = [i["step"] for i in json.loads(r["items"])]
    steps = list(roots)
    for root in roots:   # the taint of several interventions is the union of their descendant cones
        steps += [x["step"] for x in _clone_rows(conn, TAINT_CONE, {"run": run, "step": root})]
    conn.execute("MATCH (e:Event {run: $run}) WHERE e.step IN $steps AND e.seq > $at SET e.tainted = true", {"run": run, "steps": sorted(set(steps)), "at": r["at"]})
    total = conn.execute("MATCH (e:Event {run: $run}) RETURN count(e) AS n", {"run": run}).single()["n"]
    tainted = conn.execute("MATCH (e:Event {run: $run, tainted: true}) RETURN count(e) AS n", {"run": run}).single()["n"]
    by_kind = {x["kind"]: x["n"] for x in _clone_rows(conn, "MATCH (e:Event {run: $run, tainted: true}) RETURN e.kind AS kind, count(e) AS n ORDER BY n DESC", {"run": run})}
    by_agent = {x["agent"]: x["n"] for x in _clone_rows(conn, "MATCH (e:Event {run: $run, tainted: true}) RETURN e.agent AS agent, count(e) AS n ORDER BY agent", {"run": run})}
    return {"run": run, "intervention_steps": roots, "tainted_steps": sorted(set(steps)), "tainted_events": tainted,
            "untouched_events": total - tainted, "total_events": total, "by_kind": by_kind, "by_agent": by_agent}
