"""Hazards: stale reads, clobbered writes, doom loops and hallucinated APIs, detected by Cypher over the causal graph.

Loops and hallucinated APIs are one Cypher statement each (docs/QUERIES.md). Lost updates are decided by blackbox/trace/effects.py from file CONTENT. `materialise` writes the findings back into the store as
`STALE_READ` / `CLOBBERED` relationships and `Loop` nodes so that later queries (blame, waste, the viewer) can use them.
"""
from __future__ import annotations

import json

from blackbox.trace import effects

# What each assessment needs from the store (the decision itself is blackbox/trace/effects.py: it compares file CONTENT, which
# Cypher cannot diff). Versions with their bytes and writers; the file writes; and each write's declared input reads: a file_read the
# write is DERIVED_FROM by a `dataflow` edge, directly (imported traces) or through the read's tool_result (scripted runs).
VERSIONS = """
MATCH (v:FileVersion {run: $run})
OPTIONAL MATCH (w:Event)-[:WROTE]->(v)
RETURN v.id AS id, v.path AS path, v.version_no AS no, v.content AS content, w.seq AS writer_seq, w.agent AS writer
ORDER BY path, no"""

WRITES = """
MATCH (ed:Event {run: $run, kind: 'file_write'})-[:WROTE]->(out:FileVersion)
OPTIONAL MATCH (ed)-[:READ]->(base:FileVersion)
RETURN ed.seq AS seq, ed.agent AS agent, out.path AS path, out.version_no AS out_no, base.version_no AS base_no
ORDER BY seq"""

DECLARED_READS = """
MATCH (ed:Event {run: $run, kind: 'file_write'})-[:WROTE]->(out:FileVersion)
MATCH (ed)-[:DERIVED_FROM {rule: 'dataflow'}]->(x:Event)
OPTIONAL MATCH (x)-[:DERIVED_FROM {rule: 'result'}]->(fr:Event {kind: 'file_read'})
WITH ed, out, CASE WHEN x.kind = 'file_read' THEN x ELSE fr END AS r
WHERE r IS NOT NULL AND r.agent = ed.agent AND r.seq < ed.seq
MATCH (r)-[:READ]->(obs:FileVersion {path: out.path})
RETURN ed.seq AS write_seq, r.seq AS read_seq, obs.version_no AS observed_no
ORDER BY write_seq, read_seq"""

# The materialised result, for the browser and for readers that cannot run Python: one row per outdated read of a file that
# another agent changed in between, with what the content check concluded. `effect` is the content fact; STALE_READ alone is
# only ordering. Written by `materialise`; absent from stores recorded before assess/2 (see `stale_derived`).
STALE_READS = """
MATCH (r:Event {run: $run, kind: 'file_read'})-[s:STALE_READ]->(w:Event {run: $run})
MATCH (ed:Event {run: $run, kind: 'file_write', agent: r.agent})-[:ASSESSED]->(a:Assessment {freshness: 'outdated', read_seq: r.seq})
WHERE a.write_seq = ed.seq AND s.write_seq = ed.seq
RETURN r.seq AS read_seq, r.agent AS reader, s.stale_version AS stale_version, w.seq AS overwritten_at, w.agent AS other_agent,
       s.lost_version AS lost_version, ed.seq AS write_seq, s.effect AS effect, s.end_state AS end_state, s.severity AS severity
ORDER BY read_seq, overwritten_at"""

# Supported losses: an outdated read whose write removed (or partly removed) an intervening change. Same row shape as STALE_READS
# plus the lines concerned.
CLOBBERS = """
MATCH (ed:Event {run: $run})-[c:CLOBBERED]->(w:Event {run: $run})
RETURN ed.seq AS write_seq, ed.agent AS writer, w.seq AS lost_event, w.agent AS other_agent, c.effect AS effect, c.end_state AS end_state,
       c.severity AS severity, c.lost_version AS lost_version, c.clobbering_version AS clobbering_version, c.affected AS affected
ORDER BY write_seq, lost_event"""

# What was assessed, and how: one node per file write. `unassessable` rows say why.
ASSESSMENTS = """
MATCH (ed:Event {run: $run})-[:ASSESSED]->(a:Assessment)
RETURN ed.seq AS write_seq, ed.agent AS writer, a.path AS path, a.freshness AS freshness, a.effect AS effect, a.end_state AS end_state,
       a.verdict AS verdict, a.reasons AS reasons
ORDER BY write_seq"""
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
CLEAR_ASSESSMENTS = "MATCH (a:Assessment {run: $run}) DETACH DELETE a"
CLEAR_LOOPS = "MATCH (l:Loop {run: $run}) DETACH DELETE l"


def severity(kind: str, **f) -> str:
    """STALE_READ / CLOBBERED: high = a lost change is still missing at the end; medium = it was lost and later (partly) restored,
    or the check could not tell; low = the stale read cost nothing. LOOP: by repeat count."""
    if kind == "LOOP":
        return "high" if f["n"] >= 5 else "medium"
    effect, end = f.get("effect"), f.get("end_state")
    if effect in ("removed", "partial"):
        return "high" if end in ("still missing", "unknown") else "medium"
    if effect in ("preserved", "absent_at_head"):
        return "low"
    return "medium"


def _facts(conn, run: str):

    rows = lambda q: [r.data() for r in conn.execute(q, {"run": run}).fetchall()]  # noqa: E731
    versions: dict[str, dict[int, dict]] = {}
    for v in rows(VERSIONS):
        versions.setdefault(v["path"], {})[v["no"]] = v
    reads: dict[int, dict] = {}
    for r in rows(DECLARED_READS):                       # the latest declared read of the file is the one the write was built on
        reads[r["write_seq"]] = {"seq": r["read_seq"], "observed_no": r["observed_no"]}
    row = conn.execute("MATCH (r:Run {id: $run}) RETURN r.kind AS kind", {"run": run}).fetchone()
    imported = row is not None and row["kind"] == "imported"
    return rows(WRITES), versions, reads, imported


def assess_run(conn, run: str) -> list[dict]:
    """Every file write that replaced an earlier version, assessed (effects.assess_write). Pure function of the store's recorded facts."""
    writes, versions, reads, imported = _facts(conn, run)
    out = []
    for w in writes:
        if not w["out_no"]:
            continue                                      # created the file: nothing was replaced
        vs = versions[w["path"]]
        a = effects.assess_write(w, vs, max(vs), reads.get(w["seq"]), declared_base=imported)
        a["read_agent"] = w["agent"]
        a["versions"] = {n: vs[n]["id"] for n in vs}
        out.append(a)
    return out


def coverage(assessments: list[dict]) -> dict:
    c = {"writes": len(assessments), "assessed": 0, "clean": 0, "stale_preserved": 0, "lost": 0, "partial": 0,
         "removal_after_fresh_read": 0, "unassessable": 0}
    for a in assessments:
        v = a["verdict"]
        if v == effects.UNASSESSABLE:
            c["unassessable"] += 1
            continue
        c["assessed"] += 1
        key = {effects.CLEAN: "clean", effects.STALE_KEPT: "stale_preserved", effects.STALE_UNAFFECTED: "stale_preserved",
               effects.LOST: "lost", effects.PARTIAL_LOST: "partial", effects.FRESH_REMOVAL: "removal_after_fresh_read"}[v]
        c[key] += 1
    return c


def _rows_for(run: str, a: dict) -> tuple[list[dict], list[dict]]:
    """(stale_reads, clobbered) rows of one assessment: one per intervening version written by another agent."""
    stale, lost = [], []
    if a["freshness"] != "outdated":
        return stale, lost
    ids = a["versions"]
    for i in a["intervening"]:
        if i["own"]:
            continue
        row = {"read_seq": a["read_seq"], "reader": a["writer"], "read_step": None, "stale_version": ids[a["observed_version"]],
               "overwritten_at": i["event"], "other_agent": i["agent"], "lost_version": ids[i["version"]],
               "write_seq": a["write_seq"], "clobbering_version": ids[a["result_version"]],
               "overwrote_it": i["version"] == a["head_version"], "lag": a["write_seq"] - i["event"],
               "effect": i["effect"], "end_state": i["end_state"], "freshness": "outdated",
               "affected": effects.affected(i), "verdict": a["verdict"]}
        row["severity"] = severity("STALE_READ", **row)
        stale.append(row)
        if i["effect"] in ("removed", "partial"):
            lost.append(row)
    return stale, lost


def find(conn, run: str, min_loop: int = 3) -> dict:
    rows = lambda q, p: [r.data() for r in conn.execute(q, p).fetchall()]  # noqa: E731
    assessments = assess_run(conn, run)
    stale, clobbered = [], []
    for a in assessments:
        s, c = _rows_for(run, a)
        stale += s
        clobbered += c
    stale.sort(key=lambda r: (r["read_seq"] or 0, r["overwritten_at"]))
    clobbered.sort(key=lambda r: (r["write_seq"], r["overwritten_at"]))
    loops = rows(LOOPS, {"run": run, "min": min_loop})
    for l in loops:
        l["severity"] = severity("LOOP", **l)
    return {"run": run, "algo": effects.ALGO, "stale_reads": stale, "clobbered": clobbered, "assessments": assessments,
            "coverage": coverage(assessments), "loops": loops, "hallucinations": rows(HALLUCINATIONS, {"run": run})}


def lost_events(found: dict, run: str) -> set[str]:
    """Event ids whose change a later write removed (supported loss only). The single definition used by blame, waste and the viewer."""
    return {f"{run}:{c['overwritten_at']}" for c in found["clobbered"]}


def clobbering_events(found: dict, run: str) -> set[str]:
    return {f"{run}:{c['write_seq']}" for c in found["clobbered"]}


def materialise(conn, run: str, found: dict) -> dict:
    """Write the findings into the store (idempotent: previous derived findings for the run are replaced). Needs a writable conn.

    Derived data only: events, versions and the hash chain are never touched, so `verify --pin` is unaffected."""
    from blackbox.trace.model import ensure_schema
    ensure_schema(conn)
    conn.execute(CLEAR, {"run": run})
    conn.execute(CLEAR_ASSESSMENTS, {"run": run})
    conn.execute(CLEAR_LOOPS, {"run": run})
    for a in found["assessments"]:
        aid = f"{run}:assess:{a['write_seq']}"
        conn.execute(
            "MATCH (ed:Event {id: $ed}) CREATE (ed)-[:ASSESSED]->(:Assessment {id: $id, run: $run, write_seq: $seq, path: $path, "
            "freshness: $fresh, effect: $effect, end_state: $end, verdict: $verdict, read_seq: $read, base_version: $base, "
            "observed_version: $obs, head_version: $head, reasons: $reasons, evidence: $evidence, algo: $algo})",
            {"ed": f"{run}:{a['write_seq']}", "id": aid, "run": run, "seq": a["write_seq"], "path": a["path"], "fresh": a["freshness"],
             "effect": a["effect"], "end": a["end_state"], "verdict": a["verdict"], "read": a["read_seq"], "base": a["base_version"],
             "obs": a["observed_version"], "head": a["head_version"], "reasons": json.dumps(a["reasons"]),
             "evidence": json.dumps(a["intervening"], sort_keys=True), "algo": a["algo"]})
    for s in found["stale_reads"]:
        conn.execute(
            "MATCH (r:Event {id: $r}), (w:Event {id: $w}) "
            "CREATE (r)-[:STALE_READ {severity: $sev, effect: $effect, end_state: $end, stale_version: $old, lost_version: $lost, "
            "other_agent: $other, overwritten_at: $ow, write_seq: $ed, algo: $algo}]->(w)",
            {"r": f"{run}:{s['read_seq']}", "w": f"{run}:{s['overwritten_at']}", "sev": s["severity"], "effect": s["effect"],
             "end": s["end_state"], "old": s["stale_version"], "lost": s["lost_version"], "other": s["other_agent"],
             "ow": s["overwritten_at"], "ed": s["write_seq"], "algo": effects.ALGO})
    for c in found["clobbered"]:
        conn.execute(
            "MATCH (ed:Event {id: $ed}), (w:Event {id: $w}) "
            "CREATE (ed)-[:CLOBBERED {severity: $sev, effect: $effect, end_state: $end, lost_version: $lost, clobbering_version: $out, "
            "other_agent: $other, affected: $affected, algo: $algo}]->(w)",
            {"ed": f"{run}:{c['write_seq']}", "w": f"{run}:{c['overwritten_at']}", "sev": c["severity"], "effect": c["effect"],
             "end": c["end_state"], "lost": c["lost_version"], "out": c["clobbering_version"], "other": c["other_agent"],
             "affected": json.dumps(c["affected"]), "algo": effects.ALGO})
    for i, l in enumerate(found["loops"], 1):
        lid = f"{run}:loop{i}"
        conn.execute("CREATE (:Loop {id: $id, run: $run, agent: $agent, repeats: $n, severity: $sev, call_hash: $call, error_hash: $err})",
                     {"id": lid, "run": run, "agent": l["agent"], "n": l["n"], "sev": l["severity"], "call": l["call"], "err": l["error"]})
        conn.execute("UNWIND $seqs AS s MATCH (l:Loop {id: $id}), (e:Event {id: $run + ':' + toString(s)}) CREATE (l)-[:REPEATS]->(e)",
                     {"id": lid, "run": run, "seqs": l["seqs"]})
    conn.execute("MATCH (r:Run {id: $run}) SET r.assessment_algo = $algo, r.assessment_coverage = $cov",
                 {"run": run, "algo": effects.ALGO, "cov": json.dumps(found["coverage"], sort_keys=True)})
    return {"assessments": len(found["assessments"]), "stale_reads": len(found["stale_reads"]), "clobbered": len(found["clobbered"]),
            "loops": len(found["loops"])}


def stale_derived(conn, run: str) -> bool:
    """True when the store holds hazard edges from before assess/2 (or none were materialised): a read-only viewer must not
    present them as current. Python readers never use them (they recompute with `find`)."""
    row = conn.execute("MATCH (r:Run {id: $run}) RETURN r.assessment_algo AS algo", {"run": run}).single()
    return row is None or row["algo"] != effects.ALGO