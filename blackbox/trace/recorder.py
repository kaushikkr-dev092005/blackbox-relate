"""Write an engine's output into a Relate store as the causal graph (docs/SCHEMA.md), with a hash chain per run.

One process owns the store; each run is written in a single explicit transaction, in batched UNWIND statements.
"""
from __future__ import annotations

import json
from pathlib import Path

from blackbox.store import open_store
from blackbox.trace.engine import STRUCTURAL_RULES, Engine, EventRec, Scenario
from blackbox.trace.model import GENESIS, SCHEMA, chain_hash, ensure_schema, sha256

BATCH = 400


def _batches(rows: list, size: int = BATCH):
    for i in range(0, len(rows), size):
        yield rows[i:i + size]


def event_rows(run: str, engine: Engine) -> tuple[list[dict], str]:
    """Materialise the engine's events with their hash chain. Returns (rows, head_hash)."""
    rows, prev = [], GENESIS
    ver_writer = {v.id: v.writer_seq for v in engine.all_versions}
    for ev in engine.events:
        row = {
            "id": f"{run}:{ev.seq}", "run": run, "seq": ev.seq, "kind": ev.kind, "agent": ev.agent, "step": ev.step,
            "ekey": ev.ekey, "name": ev.name, "status": ev.status, "payload": ev.payload, "payload_hash": ev.payload_hash,
            "input_hash": ev.input_hash, "payload_bytes": len(ev.payload.encode("utf-8")),
            "ts": ev.ts,
            "parents": ev.parents, "reads": ev.reads, "wrote": ev.wrote,
        }
        if ev.duration_ms is not None:
            row["duration_ms"] = ev.duration_ms
        if ev.extra.get("workspace"):
            row["workspace"] = ev.extra["workspace"]
        if ev.extra.get("attempt"):
            row["attempt"] = ev.extra["attempt"]
            row["call_hash"] = ev.extra["call_hash"]
        row["prev_hash"] = prev
        row["hash"] = chain_hash({**row, "parents": [p for p, _ in ev.parents]}, prev)
        prev = row["hash"]
        row["tests"] = json.dumps(ev.tests, sort_keys=True) if ev.tests else None
        rows.append(row)
    return rows, prev


def write_run(conn, engine: Engine, run: str, *, kind: str, description: str, parent: str | None = None, at_seq: int | None = None) -> dict:
    """Persist one run. Everything happens in the caller's transaction."""
    ensure_schema(conn)
    rows, head = event_rows(run, engine)
    agents = sorted({e.agent for e in engine.events})
    conn.execute("CREATE (:Run {id: $id, kind: $kind, description: $d, scenario: $s, schema: $schema, head_hash: $head, "
                 "events: $n, started: $ts})",
                 {"id": run, "kind": kind, "d": description, "s": engine.sc.name, "schema": SCHEMA, "head": head,
                  "n": len(rows), "ts": rows[0]["ts"]})
    conn.execute("UNWIND $a AS a MERGE (:Agent {id: a})", {"a": [f"{run}:{a}" for a in agents]})
    for b in _batches(rows):
        conn.execute(
            "UNWIND $r AS r CREATE (:Event {id: r.id, run: r.run, seq: r.seq, kind: r.kind, agent: r.agent, step: r.step, ekey: r.ekey, "
            "name: r.name, status: r.status, payload: r.payload, payload_hash: r.payload_hash, input_hash: r.input_hash, "
            "payload_bytes: r.payload_bytes, ts: r.ts, hash: r.hash, prev_hash: r.prev_hash, duration_ms: r.duration_ms, "
            "attempt: r.attempt, call_hash: r.call_hash, tests: r.tests, workspace: r.workspace})", {"r": b})
    conn.execute("MATCH (r:Run {id: $run}), (e:Event {run: $run}) CREATE (r)-[:HAS_EVENT]->(e)", {"run": run})
    conn.execute("MATCH (e:Event {run: $run}) MATCH (a:Agent {id: $run + ':' + e.agent}) CREATE (a)-[:PERFORMED]->(e)", {"run": run})
    conn.execute("MATCH (a:Event {run: $run}), (b:Event {run: $run}) WHERE b.seq = a.seq + 1 CREATE (a)-[:NEXT]->(b)", {"run": run})
    derived = [{"a": r["id"], "b": f"{run}:{p}", "rule": rule, "structural": rule in STRUCTURAL_RULES}
               for r in rows for p, rule in r["parents"]]
    for b in _batches(derived):
        conn.execute("UNWIND $r AS r MATCH (a:Event {id: r.a}), (b:Event {id: r.b}) "
                     "CREATE (a)-[:DERIVED_FROM {rule: r.rule, structural: r.structural}]->(b)", {"r": b})

    files = sorted({v.path for v in engine.all_versions})
    conn.execute("UNWIND $f AS p MERGE (:File {id: $run + ':' + p, path: p, run: $run})", {"f": files, "run": run})
    vrows = [{"id": f"{run}:{v.id}", "run": run, "path": v.path, "no": v.no, "content": v.content, "content_hash": v.content_hash,
              "file": f"{run}:{v.path}", "supersedes": f"{run}:{v.supersedes}" if v.supersedes else None,
              "writer": f"{run}:{v.writer_seq}" if v.writer_seq else None} for v in engine.all_versions]
    for b in _batches(vrows, 100):
        conn.execute("UNWIND $r AS r CREATE (:FileVersion {id: r.id, run: r.run, path: r.path, version_no: r.no, content: r.content, "
                     "content_hash: r.content_hash})", {"r": b})
    conn.execute("MATCH (v:FileVersion {run: $run}) MATCH (f:File {id: $run + ':' + v.path}) CREATE (f)-[:HAS_VERSION]->(v)", {"run": run})
    conn.execute("UNWIND $r AS r MATCH (a:FileVersion {id: r.id}), (b:FileVersion {id: r.supersedes}) CREATE (a)-[:SUPERSEDES]->(b)",
                 {"r": [v for v in vrows if v["supersedes"]]})
    conn.execute("UNWIND $r AS r MATCH (e:Event {id: r.writer}), (v:FileVersion {id: r.id}) CREATE (e)-[:WROTE]->(v)",
                 {"r": [v for v in vrows if v["writer"]]})
    reads = [{"e": r["id"], "v": f"{run}:{rv}"} for r in rows for rv in r["reads"]]
    conn.execute("UNWIND $r AS r MATCH (e:Event {id: r.e}), (v:FileVersion {id: r.v}) CREATE (e)-[:READ]->(v)", {"r": reads})

    tests = sorted({t for ev in engine.events for t in ev.tests})
    conn.execute("UNWIND $t AS t MERGE (:Test {id: $run + ':' + t, nodeid: t, run: $run})", {"t": tests, "run": run})
    trig = [{"e": f"{run}:{ev.seq}", "t": f"{run}:{t}", "result": res} for ev in engine.events for t, res in ev.tests.items()]
    for b in _batches(trig):
        conn.execute("UNWIND $r AS r MATCH (e:Event {id: r.e}), (t:Test {id: r.t}) CREATE (e)-[:TRIGGERED {result: r.result}]->(t)", {"r": b})
    if parent:
        conn.execute("MATCH (a:Run {id: $a}), (b:Run {id: $b}) CREATE (a)-[:FORKED_FROM {at_seq: $s}]->(b)", {"a": run, "b": parent, "s": at_seq})
    return {"run": run, "events": len(rows), "head_hash": head, "versions": len(vrows), "tests": len(tests)}


def record(scenario: Scenario, run: str, store: str | Path, *, kind: str, description: str = "") -> dict:
    """Execute a scenario for real and write it to `store` (created if needed)."""
    engine = Engine(scenario)
    engine.run()
    return persist(engine, run, store, kind=kind, description=description or scenario.description)


def persist(engine: Engine, run: str, store: str | Path, *, kind: str, description: str) -> dict:
    conn = open_store(store)
    try:
        conn.autocommit = False
        try:
            if conn.execute("MATCH (r:Run {id: $run}) RETURN r.id", {"run": run}).fetchone():
                raise ValueError(f"run {run!r} already exists")
            summary = write_run(conn, engine, run, kind=kind, description=description)
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.autocommit = True
    finally:
        conn.close()
    return summary
