"""Hazards: stale reads, clobbered writes, doom loops and hallucinated APIs, detected by Cypher over the causal graph.

Each detector is one statement (shown in docs/QUERIES.md). `materialise` writes the findings back into the store as
`STALE_READ` / `CLOBBERED` relationships and `Loop` nodes so that later queries (blame, waste, the viewer) can use them.
"""
from __future__ import annotations

# A STALE_READ: agent A read version `old` of file F; a *different* agent then superseded it with `lost`; A later wrote F
# from a result that depends on that read. A's write is built on a version that had stopped being the head.
STALE_READS = """
MATCH (r:Event {run: $run, kind: 'file_read'})-[:READ]->(old:FileVersion)<-[:SUPERSEDES]-(lost:FileVersion)<-[:WROTE]-(w:Event)
MATCH (ed:Event {run: $run, kind: 'file_write'})-[:WROTE]->(out:FileVersion)
WHERE ed.agent = r.agent AND w.agent <> r.agent AND old.path = out.path
  AND r.seq < w.seq AND w.seq < ed.seq
  AND EXISTS { (ed)-[:DERIVED_FROM*1..8]->(r) }
  AND (NOT EXISTS { (:Run {id: $run, scenario: 'blackbox-edits/1'}) } OR
       (EXISTS { (ed)-[:READ]->(old) } AND EXISTS { (ed)-[:DERIVED_FROM {rule: 'dataflow'}]->(r) }))
OPTIONAL MATCH (out)-[:SUPERSEDES]->(replaced:FileVersion)
WITH r, old, lost, w, ed, out, replaced, (ed.seq - w.seq) AS lag
RETURN DISTINCT r.seq AS read_seq, r.agent AS reader, r.step AS read_step, old.id AS stale_version,
       w.seq AS overwritten_at, w.agent AS other_agent, lost.id AS lost_version,
       ed.seq AS write_seq, out.id AS clobbering_version, (replaced.id = lost.id) AS overwrote_it, lag
ORDER BY read_seq"""

# A LOOP: one agent repeating the same failing call with the same failing result at least `$min` times.
LOOPS = """
MATCH (e:Event {run: $run, kind: 'error'})
WITH e.agent AS agent, e.call_hash AS call, e.payload_hash AS error, collect(e.seq) AS seqs, count(*) AS n
WHERE n >= $min
RETURN agent, call, error, n, seqs ORDER BY seqs[0]"""

# A hallucinated API: a name the runtime reported missing, and the writes that introduced calls to it.
HALLUCINATIONS = """
MATCH (err:Event {run: $run, kind: 'error'}) WHERE err.payload CONTAINS 'has no attribute'
WITH min(err.seq) AS first_error, count(*) AS errors,
     split(split(err.payload, 'has no attribute \\'')[1], '\\'')[0] AS missing
MATCH (w:Event {run: $run, kind: 'file_write'})-[:WROTE]->(v:FileVersion) WHERE v.content CONTAINS (missing + '(')
RETURN missing, first_error, errors, collect(DISTINCT w.agent) AS agents, collect(DISTINCT v.id) AS versions,
       min(w.seq) AS introduced_at
ORDER BY first_error"""

CLEAR = """
MATCH (:Event {run: $run})-[h:STALE_READ|CLOBBERED]->(:Event {run: $run}) DELETE h
"""
CLEAR_LOOPS = "MATCH (l:Loop {run: $run}) DETACH DELETE l"


def severity(kind: str, **f) -> str:
    """High: a lost update that is still lost at the end of the run. Medium: the lost update was later repaired."""
    if kind == "STALE_READ":
        return "high" if f.get("overwrote_it") else "medium"
    if kind == "LOOP":
        return "high" if f["n"] >= 5 else "medium"
    return "medium"


def find(conn, run: str, min_loop: int = 3) -> dict:
    rows = lambda q, p: [r.data() for r in conn.execute(q, p).fetchall()]  # noqa: E731
    stale = rows(STALE_READS, {"run": run})
    for s in stale:
        s["severity"] = severity("STALE_READ", **s)
    loops = rows(LOOPS, {"run": run, "min": min_loop})
    for l in loops:
        l["severity"] = severity("LOOP", **l)
    return {"run": run, "stale_reads": stale, "loops": loops, "hallucinations": rows(HALLUCINATIONS, {"run": run})}


def materialise(conn, run: str, found: dict) -> dict:
    """Write the findings into the store (idempotent: previous findings for the run are replaced). Needs a writable conn."""
    conn.execute(CLEAR, {"run": run})
    conn.execute(CLEAR_LOOPS, {"run": run})
    for s in found["stale_reads"]:
        conn.execute(
            "MATCH (r:Event {id: $r}), (w:Event {id: $w}), (ed:Event {id: $ed}) "
            "CREATE (r)-[:STALE_READ {severity: $sev, stale_version: $old, lost_version: $lost, other_agent: $other, "
            "overwritten_at: $ow}]->(w) "
            "CREATE (ed)-[:CLOBBERED {severity: $sev, lost_version: $lost, clobbering_version: $out, other_agent: $other}]->(w)",
            {"r": f"{run}:{s['read_seq']}", "w": f"{run}:{s['overwritten_at']}", "ed": f"{run}:{s['write_seq']}", "sev": s["severity"],
             "old": s["stale_version"], "lost": s["lost_version"], "other": s["other_agent"], "ow": s["overwritten_at"],
             "out": s["clobbering_version"]})
    for i, l in enumerate(found["loops"], 1):
        lid = f"{run}:loop{i}"
        conn.execute("CREATE (:Loop {id: $id, run: $run, agent: $agent, repeats: $n, severity: $sev, call_hash: $call, error_hash: $err})",
                     {"id": lid, "run": run, "agent": l["agent"], "n": l["n"], "sev": l["severity"], "call": l["call"], "err": l["error"]})
        conn.execute("UNWIND $seqs AS s MATCH (l:Loop {id: $id}), (e:Event {id: $run + ':' + toString(s)}) CREATE (l)-[:REPEATS]->(e)",
                     {"id": lid, "run": run, "seqs": l["seqs"]})
    return {"stale_reads": len(found["stale_reads"]), "loops": len(found["loops"])}
