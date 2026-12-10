"""Blame: the causal ancestors of a target, the events it influenced, and ranked root-cause CANDIDATES with evidence.

Everything is Cypher. Cones use `SHORTEST 1 (...)-[:DERIVED_FROM]->+(...)`, which is reachability by shortest path.
(An unbounded `-[:DERIVED_FROM*]->` enumerates *paths* and grows exponentially on this graph: 11,387 paths within 14
hops of one commit. See docs/RELATE_NOTES.md.)

The ranking is a transparent heuristic over recorded evidence, not a verdict. Each candidate lists exactly which pieces
of evidence it earned. Causality here is inferred from data flow (docs/CAUSALITY.md).
"""
from __future__ import annotations

import re

TARGET_BY_SEQ = "MATCH (e:Event {run: $run, seq: $seq}) RETURN e.id AS id, e.seq AS seq, e.kind AS kind, e.agent AS agent, e.name AS name, e.status AS status"
TARGET_BY_STEP = "MATCH (e:Event {run: $run, step: $step}) RETURN e.id AS id, e.seq AS seq, e.kind AS kind, e.agent AS agent, e.name AS name, e.status AS status ORDER BY seq"
TARGET_FINAL_COMMIT = "MATCH (e:Event {run: $run, kind: 'commit'}) RETURN e.id AS id, e.seq AS seq, e.kind AS kind, e.agent AS agent, e.name AS name, e.status AS status ORDER BY seq DESC LIMIT 1"
# a test: its last failing test_run, as an event
TARGET_TEST = ("MATCH (e:Event {run: $run, kind: 'test_run'})-[t:TRIGGERED {result: 'fail'}]->(:Test {nodeid: $test}) "
               "RETURN e.id AS id, e.seq AS seq, e.kind AS kind, e.agent AS agent, e.name AS name, e.status AS status ORDER BY seq DESC LIMIT 1")
# a file: its last write; `file:line` adds the version whose content has that line
TARGET_FILE = ("MATCH (e:Event {run: $run, kind: 'file_write'})-[:WROTE]->(v:FileVersion {path: $path}) "
               "RETURN e.id AS id, e.seq AS seq, e.kind AS kind, e.agent AS agent, e.name AS name, e.status AS status ORDER BY seq DESC LIMIT 1")

ANCESTORS = """
MATCH p = SHORTEST 1 (t:Event {id: $id})-[:DERIVED_FROM]->+(a:Event)
RETURN a.seq AS seq, a.kind AS kind, a.agent AS agent, a.step AS step, a.name AS name, a.status AS status, length(p) AS hops
ORDER BY seq"""
DESCENDANTS = """
MATCH p = SHORTEST 1 (t:Event {id: $id})<-[:DERIVED_FROM]-+(d:Event)
RETURN d.seq AS seq, d.kind AS kind, d.agent AS agent, d.step AS step, d.name AS name, d.status AS status, length(p) AS hops
ORDER BY seq"""
PATH_TO = """
MATCH (t:Event {id: $id}), (c:Event {id: $cand})
MATCH p = SHORTEST 1 (t)-[:DERIVED_FROM]->+(c)
RETURN length(p) AS hops, [x IN nodes(p) | x.seq] AS seqs,
       [x IN nodes(p) | toString(x.seq) + ' ' + x.agent + ' ' + x.kind + ' ' + x.name] AS labels, [r IN relationships(p) | r.rule] AS rules"""
# What does a candidate write feed? failing tests among its descendants, counted per distinct test_run event.
FEEDS_FAILURES = """
MATCH (w:Event {id: $cand})
MATCH p = SHORTEST 1 (w)<-[:DERIVED_FROM]-+(e:Event {kind: 'error'})
RETURN count(DISTINCT e) AS failing"""
# Names the runtime reported missing ("has no attribute 'x'") that this write introduced as a call `x(`.
INTRODUCED_MISSING = """
MATCH (w:Event {id: $cand})-[:WROTE]->(v:FileVersion)
MATCH (err:Event {run: $run, kind: 'error'}) WHERE err.payload CONTAINS 'has no attribute'
WITH v, err, split(split(err.payload, 'has no attribute \\'')[1], '\\'')[0] AS missing
WHERE v.content CONTAINS (missing + '(')
RETURN DISTINCT missing, min(err.seq) AS first_error, count(DISTINCT err) AS errors"""
# Failing tests whose own message mentions a symbol this write ADDED relative to the version it replaced.
LOST_LINES = """
MATCH (w:Event {id: $cand})-[:WROTE]->(new:FileVersion)
OPTIONAL MATCH (new)-[:SUPERSEDES]->(old:FileVersion)
RETURN new.content AS new_content, old.content AS old_content"""
HAZARD_ROLES = """
MATCH (w:Event {id: $cand})
OPTIONAL MATCH (w)<-[c:CLOBBERED]-(:Event) WITH w, count(c) AS lost_to
OPTIONAL MATCH (w)-[c2:CLOBBERED]->(:Event) WITH w, lost_to, count(c2) AS clobbers
OPTIONAL MATCH (w)-[:WROTE]->(v:FileVersion)
RETURN lost_to, clobbers, v.id AS version, v.content AS content"""


def resolve_target(conn, run: str, target: str) -> dict:
    """target: an event seq or id, `step:<id>`, `test:<nodeid>`, `commit`, `file:<path>` or `file:<path>:<line>`."""
    one = lambda q, p: next(iter([r.data() for r in conn.execute(q, p).fetchall()]), None)  # noqa: E731
    if re.fullmatch(r"\d+", target):
        got = one(TARGET_BY_SEQ, {"run": run, "seq": int(target)})
    elif target == "commit":
        got = one(TARGET_FINAL_COMMIT, {"run": run})
    elif target.startswith("step:"):
        got = one(TARGET_BY_STEP, {"run": run, "step": target[5:]})
    elif target.startswith("test:"):
        got = one(TARGET_TEST, {"run": run, "test": target[5:]})
    elif target.startswith("file:"):
        path = target[5:]
        m = re.fullmatch(r"(.+?):(\d+)", path)
        if m:
            path = m.group(1)
        got = one(TARGET_FILE, {"run": run, "path": path})
    else:
        got = one("MATCH (e:Event {id: $id}) RETURN e.id AS id, e.seq AS seq, e.kind AS kind, e.agent AS agent, e.name AS name, e.status AS status",
                  {"id": target})
    if not got:
        raise LookupError(f"no event matches target {target!r} in run {run!r}")
    return got


def summarise(rows: list[dict]) -> dict:
    kinds: dict[str, int] = {}
    agents: dict[str, int] = {}
    for r in rows:
        kinds[r["kind"]] = kinds.get(r["kind"], 0) + 1
        agents[r["agent"]] = agents.get(r["agent"], 0) + 1
    return {"count": len(rows), "by_kind": dict(sorted(kinds.items(), key=lambda kv: -kv[1])), "by_agent": dict(sorted(agents.items()))}


def candidates(conn, run: str, target: dict, ancestors: list[dict]) -> list[dict]:
    from blackbox.trace import hazards
    live = hazards.find(conn, run)   # evidence must not depend on whether `hazards` was run before
    clobbering = hazards.clobbering_events(live, run)   # supported loss only: a stale read that kept the change accuses nobody
    lost = hazards.lost_events(live, run)
    """File writes inside the target's ancestor cone, ranked by the evidence recorded for them."""
    out = []
    for a in ancestors:
        if a["kind"] != "file_write":
            continue
        cand = f"{run}:{a['seq']}"
        role = conn.execute(HAZARD_ROLES, {"cand": cand}).single().data()
        role["clobbers"] = role["clobbers"] or (1 if cand in clobbering else 0)
        role["lost_to"] = role["lost_to"] or (1 if cand in lost else 0)
        path = conn.execute(PATH_TO, {"id": target["id"], "cand": cand}).single()
        introduced = [r.data() for r in conn.execute(INTRODUCED_MISSING, {"cand": cand, "run": run}).fetchall()]
        direct = path.data() if path else None
        data_flow = bool(direct and any(rule in ("dataflow", "result", "consumes", "version") for rule in direct["rules"]))
        evidence, score = [], 0.0
        if role["clobbers"]:
            for c in (c for c in live["clobbered"] if f"{run}:{c['write_seq']}" == cand):
                part = "removed" if c["effect"] == "removed" else "partly removed"
                evidence.append(f"wrote from an outdated read (v{c['stale_version'].rsplit('@v', 1)[-1]}) and {part} {c['other_agent']}'s change "
                                f"from #{c['overwritten_at']} (CLOBBERED); end state: {c['end_state']}")
            score += 5
        if role["lost_to"]:
            evidence.append("was itself lost to a later clobbering write"); score += 2
        for m in introduced:
            evidence.append(f"introduced a call to `{m['missing']}`, which the runtime reported missing in {m['errors']} failing results "
                            f"(first at seq {m['first_error']})")
            score += 4
        if data_flow:
            evidence.append("reaches the target through a data-flow edge (not only because the tests ran in a tree containing it)"); score += 1
        else:
            evidence.append("reaches the target only through the workspace (the tests ran in a tree containing this write)")
        evidence.append(f"{a['hops']} causal hop{'s' if a['hops'] != 1 else ''} from the target"); score += max(0.0, 2.0 - 0.3 * a["hops"])
        out.append({"seq": a["seq"], "agent": a["agent"], "file": a["name"], "version": role["version"], "hops": a["hops"],
                    "score": round(score, 2), "evidence": evidence, "path": path.data() if path else None})
    return group_repeats(sorted(out, key=lambda c: (-c["score"], c["seq"])))


def group_repeats(ranked: list[dict]) -> list[dict]:
    """Rewrites that carry the same hazard are one defect: keep the strongest-evidence write, list the repeats."""
    seen: dict[tuple, dict] = {}
    result: list[dict] = []
    for c in ranked:
        key = next((e for e in c["evidence"] if e.startswith("introduced a call to")), None)
        key = (key.split("which the runtime reported missing")[0],) if key else None
        if key and key in seen:
            seen[key].setdefault("also", []).append({"seq": c["seq"], "agent": c["agent"], "file": c["file"]})
            continue
        if key:
            seen[key] = c
        result.append(c)
    for c in result:
        if c.get("also"):
            c["evidence"].append(f"the same bad call is repeated in {len(c['also'])} more write(s): "
                                 + ", ".join(f"seq {a['seq']} ({a['agent']}, {a['file']})" for a in c["also"]))
            c["also"].sort(key=lambda a: a["seq"])
    return result


def blame(conn, run: str, target: str, top: int = 5) -> dict:
    t = resolve_target(conn, run, target)
    anc = [r.data() for r in conn.execute(ANCESTORS, {"id": t["id"]}).fetchall()]
    desc = [r.data() for r in conn.execute(DESCENDANTS, {"id": t["id"]}).fetchall()]
    cands = candidates(conn, run, t, anc)
    return {"run": run, "target": t, "ancestors": summarise(anc), "descendants": summarise(desc), "candidates": cands[:top],
            "candidate_count": len(cands),
            "caveat": "Candidates are ranked by recorded evidence; causality is inferred from data flow (docs/CAUSALITY.md). "
                      "This is not a single proven root cause."}
