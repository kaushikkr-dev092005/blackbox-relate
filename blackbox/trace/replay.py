"""Incremental replay: re-execute only the tainted steps of a fork; reuse the recorded events of everything else.

Executors (the interface in `Executor`) decide how a tainted step is re-executed:
  recorded  reuses recorded outputs for every step, tainted or not. Nothing is re-executed. A control: its diff against the
            parent must be empty, and it proves the recording is replayable.
  scripted  re-executes tainted steps with the scenario's deterministic decision functions and runs the real file operations
            and the real `pytest`. This powers the deterministic demo.
  live      would call a language model for tainted steps. NOT IMPLEMENTED: model calls are not deterministic, and this
            project records no model output. The class exists so the interface is explicit and the failure is loud.

The same `Engine` records and replays (blackbox/trace/engine.py), so replay needs no second implementation of the effects.
An untainted event whose inputs changed raises `ReplayLeak`, which means the causal graph is missing an edge.
"""
from __future__ import annotations

import json
from dataclasses import dataclass

from blackbox.trace.engine import Engine, ReplayLeak, Scenario
from blackbox.trace.model import ensure_schema
from blackbox.trace.recorder import write_run


class Executor:
    name = "?"

    def tainted_steps(self, run_tainted: set[str], all_steps: set[str]) -> set[str]:
        raise NotImplementedError


class RecordedExecutor(Executor):
    """Reuse every recorded output; re-execute nothing."""
    name = "recorded"

    def tainted_steps(self, run_tainted, all_steps):
        return set()


class ScriptedExecutor(Executor):
    """Re-execute the tainted steps with the scenario's deterministic decision functions and real effects."""
    name = "scripted"

    def tainted_steps(self, run_tainted, all_steps):
        return set(run_tainted)


class LiveExecutor(Executor):
    """Placeholder for a language-model executor. Deliberately not implemented (see the module docstring)."""
    name = "live"

    def tainted_steps(self, run_tainted, all_steps):
        raise NotImplementedError("the live executor is not implemented: LLM calls are not deterministic and this project records no "
                                  "model output. Use --executor scripted for the deterministic demo.")


EXECUTORS = {"recorded": RecordedExecutor, "scripted": ScriptedExecutor, "live": LiveExecutor}


def load_recorded(conn, run: str) -> dict[str, list[dict]]:
    """The fork's recorded events grouped by step, in the shape the engine reuses (including file contents)."""
    rows = [r.data() for r in conn.execute(
        "MATCH (e:Event {run: $run}) OPTIONAL MATCH (e)-[:WROTE]->(v:FileVersion) "
        "RETURN e.seq AS seq, e.step AS step, e.ekey AS ekey, e.payload AS payload, e.payload_hash AS payload_hash, "
        "e.input_hash AS input_hash, e.tests AS tests, e.duration_ms AS duration_ms, e.ts AS ts, e.tainted AS tainted, v.content AS content "
        "ORDER BY seq", {"run": run}).fetchall()]
    out: dict[str, list[dict]] = {}
    for r in rows:
        r["sub"] = r["ekey"].split("#", 1)[1]
        r["tests"] = json.loads(r["tests"]) if r["tests"] else {}
        out.setdefault(r["step"], []).append(r)
    return out


@dataclass
class ReplayResult:
    engine: Engine
    reexecuted_events: int
    reused_events: int
    inserted_events: int
    total_events: int
    live_steps: list[str]
    reused_steps: list[str]
    recorded_total: int = 0

    @property
    def removed_events(self) -> int:
        """Recorded events the replay no longer produces (for example the error event of a test run that now passes)."""
        return self.recorded_total - self.reexecuted_events - self.reused_events

    @property
    def reexecuted_pct(self) -> float:
        return round(100.0 * self.reexecuted_events / self.recorded_total, 1) if self.recorded_total else 0.0


def replay(conn, scenario: Scenario, run: str, executor: str = "scripted") -> ReplayResult:
    """Replay fork `run` in memory. Does not write; see `commit_replay`."""
    meta = conn.execute("MATCH (r:Run {id: $r}) RETURN r.kind AS kind, r.interventions AS items", {"r": run}).single()
    if meta is None or meta["kind"] != "fork":
        raise ValueError(f"{run!r} is not a fork")
    ex = EXECUTORS[executor]()
    recorded = load_recorded(conn, run)
    all_steps = {s.id for s in scenario.steps}
    tainted_in_store = {r["step"] for rows in recorded.values() for r in rows if r["tainted"]}
    live = ex.tainted_steps(tainted_in_store, all_steps)
    items = json.loads(meta["items"]) if meta["items"] else []
    overrides = {i["step"]: i["set"] for i in items if i["set"]}
    wrong = {i["step"] for i in items if i["mark_wrong"]}
    if executor == "recorded":
        live, overrides, wrong = set(), {}, set()
    engine = Engine(scenario, recorded=recorded, tainted=live, overrides=overrides, wrong=wrong)
    engine.run()
    reexec = sum(1 for e in engine.events if not e.reused)
    recorded_total = sum(len(v) for v in recorded.values())
    inserted = sum(1 for e in engine.events if e.inserted)
    return ReplayResult(engine, reexec - inserted, len(engine.events) - reexec, inserted, len(engine.events), engine.live_steps,
                        engine.reused_steps, recorded_total)


def commit_replay(conn, result: ReplayResult, source_fork: str, name: str, parent: str, at_seq: int) -> dict:
    """Write the replayed timeline as its own run, linked to the fork it came from."""
    ensure_schema(conn)
    summary = write_run(conn, result.engine, name, kind="replay", description=f"replay of {source_fork}", parent=source_fork, at_seq=at_seq)
    conn.execute("MATCH (r:Run {id: $r}) SET r.reexecuted = $a, r.reused = $b, r.inserted = $c, r.reexecuted_pct = $p, r.root = $root",
                 {"r": name, "a": result.reexecuted_events, "b": result.reused_events, "c": result.inserted_events,
                  "p": result.reexecuted_pct, "root": parent})
    return summary


__all__ = ["replay", "commit_replay", "ReplayLeak", "ReplayResult", "EXECUTORS", "load_recorded"]
