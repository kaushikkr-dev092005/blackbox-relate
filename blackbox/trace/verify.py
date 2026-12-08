"""Tamper-EVIDENCE for the trace store: recompute every run's hash chain and report the first broken event.

The chain (docs/SCHEMA.md, "Integrity"): `hash = sha256(canonical_json(core fields) || prev_hash)`, starting from a genesis
of 64 zeros, and `Run.head_hash` is the last event's hash. Verification recomputes each hash from the stored fields and
checks the links, in Python, and cross-checks the links with one Cypher statement.

This is tamper-EVIDENT, not tamper-proof. Someone who can rewrite the whole store can recompute every hash. The defence is
to anchor the head hash somewhere the attacker cannot reach (the README, CI, a signed tag); `verify --pin` checks one.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from blackbox.trace.model import GENESIS, chain_hash

EVENTS = """
MATCH (e:Event {run: $run})
OPTIONAL MATCH (e)-[d:DERIVED_FROM]->(p:Event)
OPTIONAL MATCH (e)-[:READ]->(rv:FileVersion)
OPTIONAL MATCH (e)-[:WROTE]->(wv:FileVersion)
RETURN e.seq AS seq, e.kind AS kind, e.agent AS agent, e.step AS step, e.ekey AS ekey, e.name AS name, e.status AS status,
       e.payload AS payload, e.payload_hash AS payload_hash, e.hash AS hash, e.prev_hash AS prev_hash,
       collect(DISTINCT p.seq) AS parents, collect(DISTINCT rv.id) AS reads, head(collect(DISTINCT wv.id)) AS wrote
ORDER BY seq"""

BROKEN_LINKS = """
MATCH (a:Event {run: $run}), (b:Event {run: $run, seq: a.seq + 1})
WHERE b.prev_hash <> a.hash
RETURN a.seq AS seq, a.hash AS hash, b.prev_hash AS next_prev ORDER BY seq LIMIT 1"""

# a derived edge must always point backwards in time: a forward or self edge cannot occur in an honest recording
TIME_TRAVEL = """
MATCH (a:Event {run: $run})-[:DERIVED_FROM]->(b:Event {run: $run}) WHERE b.seq >= a.seq
RETURN a.seq AS seq, b.seq AS parent LIMIT 1"""


@dataclass
class RunReport:
    run: str
    events: int
    ok: bool
    head: str
    expected_head: str
    first_broken: int | None = None
    problem: str = ""
    checks: list[str] = field(default_factory=list)


def _strip_run(version_id: str, run: str) -> str:
    return version_id[len(run) + 1:] if version_id.startswith(run + ":") else version_id


def verify_run(conn, run: str) -> RunReport:
    from hashlib import sha256
    meta = conn.execute("MATCH (r:Run {id: $r}) RETURN r.head_hash AS head, r.events AS n", {"r": run}).single()
    if meta is None:
        raise LookupError(f"no run {run!r}")
    rows = [r.data() for r in conn.execute(EVENTS, {"run": run}).fetchall()]
    rep = RunReport(run, len(rows), True, GENESIS, meta["head"])
    if len(rows) != meta["n"]:
        rep.ok, rep.problem = False, f"the run declares {meta['n']} events but the store has {len(rows)}"
        rep.first_broken = min((i + 1 for i, r in enumerate(rows) if r["seq"] != i + 1), default=len(rows) + 1)
        return rep
    # parents carry their rule in the hash input via the ordered (seq, rule) pairs used when the event was written
    rules = {}
    for r in conn.execute("MATCH (a:Event {run: $run})-[d:DERIVED_FROM]->(b:Event) RETURN a.seq AS a, b.seq AS b, d.rule AS rule", {"run": run}).fetchall():
        d = r.data()
        rules.setdefault(d["a"], []).append((d["b"], d["rule"]))
    prev = GENESIS
    for i, r in enumerate(rows, 1):
        if r["seq"] != i:
            rep.ok, rep.first_broken, rep.problem = False, i, f"sequence gap: expected seq {i}, found {r['seq']}"
            return rep
        if sha256(r["payload"].encode("utf-8")).hexdigest() != r["payload_hash"]:
            rep.ok, rep.first_broken, rep.problem = False, i, "payload does not match its payload_hash (the event's content was edited)"
            return rep
        if r["prev_hash"] != prev:
            rep.ok, rep.first_broken, rep.problem = False, i, "prev_hash does not match the previous event's hash"
            return rep
        core = {"run": run, "seq": r["seq"], "kind": r["kind"], "agent": r["agent"], "step": r["step"], "ekey": r["ekey"], "name": r["name"],
                "status": r["status"], "payload_hash": r["payload_hash"], "parents": sorted(p for p, _ in rules.get(r["seq"], [])),
                "reads": sorted(_strip_run(v, run) for v in r["reads"]), "wrote": _strip_run(r["wrote"], run) if r["wrote"] else None}
        if chain_hash(core, prev) != r["hash"]:
            rep.ok, rep.first_broken = False, i
            rep.problem = "hash does not match the event's fields (a field, an edge, or a file-version link was changed)"
            return rep
        prev = r["hash"]
    rep.head = prev
    if prev != meta["head"]:
        rep.ok, rep.first_broken = False, len(rows)
        rep.problem = "the run's head_hash does not match the last event (events were truncated or appended)"
        return rep
    rep.checks.append("every hash recomputed from the stored fields and every prev_hash link matches")
    link = conn.execute(BROKEN_LINKS, {"run": run}).fetchone()   # zero rows is the healthy case, so not `.single()`
    tt = conn.execute(TIME_TRAVEL, {"run": run}).fetchone()
    if link or tt:
        rep.ok = False
        rep.first_broken = (link or tt).data()["seq"]
        rep.problem = "the Cypher cross-check found a broken link" if link else "a DERIVED_FROM edge points forward in time"
        return rep
    rep.checks.append("Cypher cross-check: no broken prev_hash link and no DERIVED_FROM edge pointing forward in time")
    return rep


def verify_store(conn, runs: list[str] | None = None, pins: dict[str, str] | None = None) -> list[RunReport]:
    actual = set(heads(conn))
    expected = set(pins or {})
    ids = runs if runs is not None else sorted(actual | expected)
    out = []
    for run in ids:
        if run not in actual:
            out.append(RunReport(run, 0, False, "", "", problem="missing run"))
            continue
        rep = verify_run(conn, run)
        if pins is not None and run not in pins:
            rep.ok = False
            rep.problem = ("unpinned run; " + rep.problem).rstrip("; ")
        elif rep.ok and pins is not None and pins[run] != rep.head:
            rep.ok, rep.first_broken = False, rep.events
            rep.problem = f"head hash {rep.head[:16]}... does not match the pinned {pins[run][:16]}... (the whole chain was rewritten)"
        out.append(rep)
    return out


def heads(conn) -> dict[str, str]:
    return {r["id"]: r["h"] for r in (x.data() for x in conn.execute("MATCH (r:Run) RETURN r.id AS id, r.head_hash AS h ORDER BY id").fetchall())}


def render(reports: list[RunReport]) -> str:
    lines = []
    for r in reports:
        if r.ok:
            lines.append(f"OK        {r.run:<18} {r.events:>4} events  head {r.head[:16]}...")
        elif r.first_broken is None:
            lines.append(f"FAILED    {r.run:<18} {r.problem}")
        else:
            lines.append(f"TAMPERED  {r.run:<18} first broken event: #{r.first_broken}  ({r.problem})")
    bad = [r for r in reports if not r.ok]
    lines.append("")
    lines.append(f"verify: {len(reports) - len(bad)}/{len(reports)} runs intact" + ("" if not bad else f"; {len(bad)} FAILED"))
    return "\n".join(lines)


def load_pins(path) -> dict[str, str]:
    pins = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(pins, dict) or not all(
        isinstance(v, str) and re.fullmatch("[0-9a-f]{64}", v) for v in pins.values()
    ):
        raise ValueError("expected a JSON object mapping run IDs to lowercase SHA-256 hashes")
    return pins
