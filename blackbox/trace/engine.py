"""The execution engine: plays a scenario, producing the event log that becomes the causal graph.

One engine serves two purposes. *Recording* executes every step. *Replay* executes only the steps whose events are
tainted by an intervention and reuses the recorded events of every other step, so "no intervention" reproduces the
original run exactly (a tested property), and an untainted event whose inputs would have changed raises `ReplayLeak`
(which means the causal graph is missing an edge: replay doubles as a completeness check of the graph).

A scenario is a deterministic program of steps in a fixed global order; that order is the interleaving of the agents.
What is authored: each agent's decisions (message text, the patch to apply). What is real: file contents, file
versions, every `pytest` run, durations and hashes. There is no language model; see docs/CAUSALITY.md.
"""
from __future__ import annotations

import datetime as dt
import time
from dataclasses import dataclass, field
from typing import Callable

from blackbox.trace.model import TestOutcome, canonical_json, sha256
from blackbox.trace.workspace import digest, run_pytest

# DERIVED_FROM.rule values. The meaning of each is documented in docs/CAUSALITY.md.
R_CONSUMES = "consumes"      # a message/commit consumed the result of an earlier tool call
R_CALL = "call"              # an effect (read, write, test) happened because of this tool call
R_RESULT = "result"          # a tool result reports this effect
R_DATAFLOW = "dataflow"      # a write's content was computed from this observation (declared by the step)
R_VERSION = "version"        # a read observed the file version written by this event
R_WORKSPACE = "workspace"    # a test run or commit saw the file version written by this event
R_SUPERSEDES = "supersedes"  # a write replaced the file version written by this event (overwrite ordering, not data flow)
STRUCTURAL_RULES = (R_SUPERSEDES,)


@dataclass
class Step:
    id: str
    agent: str
    kind: str                      # think | read | write | test | commit
    args: dict = field(default_factory=dict)
    uses: list[str] = field(default_factory=list)   # steps whose results this step consumes (declared data flow)
    fn: Callable | None = None     # think: text = fn(obs, args); write: content = fn(obs, args)
    alt: Callable | None = None    # the counterfactual used when this step is marked wrong
    path: str = ""                 # read / write target


@dataclass
class Scenario:
    name: str
    planted: bool
    base: dict[str, str]
    steps: list[Step] = field(default_factory=list)
    description: str = ""

    def add(self, step: Step) -> Step:
        assert all(s.id != step.id for s in self.steps), f"duplicate step id {step.id}"
        self.steps.append(step)
        return step

    def by_id(self) -> dict[str, Step]:
        return {s.id: s for s in self.steps}


@dataclass
class EventRec:
    seq: int
    kind: str
    agent: str
    step: str
    sub: str
    name: str
    status: str
    payload: str
    input_hash: str
    parents: list[tuple[int, str]]
    reads: list[str] = field(default_factory=list)
    wrote: str | None = None
    tests: dict[str, str] = field(default_factory=dict)
    duration_ms: float | None = None
    extra: dict = field(default_factory=dict)
    reused: bool = False
    inserted: bool = False
    ts: str = ""

    @property
    def ekey(self) -> str:
        return f"{self.step}#{self.sub}"

    @property
    def payload_hash(self) -> str:
        return sha256(self.payload)


@dataclass
class VersionRec:
    id: str
    path: str
    no: int
    content: str
    writer_seq: int | None   # seq of the file_write event; None for the initial version
    supersedes: str | None

    @property
    def content_hash(self) -> str:
        return sha256(self.content)


@dataclass
class Observed:
    """What a step produced, as seen by the steps that consume it."""
    text: str = ""
    content: str = ""
    version: str = ""
    outcome: dict | None = None
    out: list[int] = field(default_factory=list)   # event seqs a consumer derives from


class ReplayLeak(RuntimeError):
    """An event judged untainted would have had different inputs: the causal graph is missing an edge."""


class Engine:
    def __init__(self, scenario: Scenario, recorded: dict[str, list[dict]] | None = None, tainted: set[str] | None = None,
                 overrides: dict[str, dict] | None = None, wrong: set[str] | None = None):
        self.sc = scenario
        self.by_id = scenario.by_id()
        self.files = dict(scenario.base)
        self.versions: dict[str, list[VersionRec]] = {}
        self.all_versions: list[VersionRec] = []
        self.events: list[EventRec] = []
        self.obs: dict[str, Observed] = {}
        self.recorded = recorded            # replay only: step id -> recorded event dicts
        self.tainted = tainted              # None = record everything
        self.overrides = overrides or {}
        self.wrong = wrong or set()
        self.last_write_call: dict[str, str] = {}
        self.live_steps: list[str] = []
        self.reused_steps: list[str] = []
        self.inserted_steps: list[str] = []
        self.obs_kind: dict[str, Step] = {}   # steps inserted during replay (refresh reads)
        self.stands_in: dict[str, str] = {}   # refresh step id -> the original step it replaces for its consumers

    # ------------------------------------------------------------------ file versions
    def head(self, path: str) -> VersionRec:
        if path not in self.versions:
            v = VersionRec(f"{path}@v0", path, 0, self.files[path], None, None)
            self.versions[path] = [v]
            self.all_versions.append(v)
        return self.versions[path][-1]

    def new_version(self, path: str, content: str, writer_seq: int) -> VersionRec:
        prev = self.head(path) if path in self.files else None
        v = VersionRec(f"{path}@v{prev.no + 1 if prev else 0}", path, prev.no + 1 if prev else 0, content, writer_seq,
                       prev.id if prev else None)
        self.versions.setdefault(path, []).append(v)
        self.all_versions.append(v)
        self.files[path] = content
        return v

    def modified_heads(self) -> list[VersionRec]:
        return [vs[-1] for vs in self.versions.values() if vs[-1].writer_seq is not None]

    # ------------------------------------------------------------------ events
    def emit(self, step: Step, sub: str, kind: str, name: str, status: str, payload: str, parents: list[tuple[int, str]],
             env: str = "", **kw) -> EventRec:
        seq = len(self.events) + 1
        parents = sorted(set(parents))
        parent_hashes = [self.events[p - 1].payload_hash for p, _ in parents]
        ev = EventRec(seq=seq, kind=kind, agent=step.agent, step=step.id, sub=sub, name=name, status=status, payload=payload,
                      input_hash=sha256(canonical_json([f"{step.id}#{sub}", env, parent_hashes])), parents=parents,
                      ts=dt.datetime.now(dt.timezone.utc).isoformat(timespec="milliseconds"), **kw)
        self.events.append(ev)
        return ev

    def outs(self, step: Step, kinds: tuple[str, ...] | None = None) -> list[int]:
        out: list[int] = []
        for u in step.uses:
            if kinds is None or self.by_id.get(u, self.obs_kind.get(u)).kind in kinds:
                out += self.obs[u].out
        return out

    # ------------------------------------------------------------------ running
    def run(self) -> list[EventRec]:
        for step in self.sc.steps:
            self.exec_step(step)
        return self.events

    def exec_step(self, step: Step) -> None:
        live = self.tainted is None or step.id in self.tainted or step.id in self.overrides or step.id in self.wrong
        if not live and step.id not in (self.recorded or {}):
            raise KeyError(f"step {step.id} has no recorded events")
        if live:
            step = self._with_overrides(step)
            step = self._refresh_wrong_reads(step)
            self.live_steps.append(step.id)
        else:
            self.reused_steps.append(step.id)
        getattr(self, f"_do_{step.kind}")(step, live)

    def _with_overrides(self, step: Step) -> Step:
        ov = self.overrides.get(step.id)
        return Step(**{**step.__dict__, "args": {**step.args, **ov}}) if ov else step

    def _refresh_wrong_reads(self, step: Step) -> Step:
        """A consumer of a read marked wrong re-observes the file at its own time: a new read step is inserted."""
        uses = list(step.uses)
        for i, u in enumerate(uses):
            src = self.by_id.get(u)
            if u in self.wrong and src is not None and src.kind == "read":
                rid = f"{u}@refresh"
                if rid not in self.obs:
                    msgs = [x for x in step.uses if self.by_id[x].kind == "think"]
                    refresh = Step(id=rid, agent=step.agent, kind="read", path=src.path, uses=msgs)
                    self.obs_kind[rid] = refresh
                    self.inserted_steps.append(rid)
                    self._do_read(refresh, True, inserted=True)
                    self.stands_in[rid] = u
                uses[i] = rid
        return Step(**{**step.__dict__, "uses": uses}) if uses != list(step.uses) else step

    def _recorded(self, step: Step) -> list[dict]:
        return sorted(self.recorded[step.id], key=lambda r: r["seq"])

    def _check(self, evs: list[EventRec], step: Step) -> None:
        recs = self._recorded(step)
        if len(recs) != len(evs):
            raise ReplayLeak(f"{step.id}: recorded {len(recs)} events but replay produced {len(evs)}")
        for ev, rec in zip(evs, recs):
            ev.reused = True
            ev.ts = rec.get("ts") or ev.ts   # a reused event keeps the time it really happened
            if ev.input_hash != rec["input_hash"]:
                raise ReplayLeak(f"{ev.ekey}: untainted event has different inputs than recorded; a DERIVED_FROM edge is missing")
            if ev.payload_hash != rec["payload_hash"]:
                raise ReplayLeak(f"{ev.ekey}: untainted event would produce a different payload")

    def _inputs(self, step: Step) -> dict[str, Observed]:
        """The observations a decision function sees, keyed by the original step ids it was written against."""
        return {self.stands_in.get(u, u): self.obs[u] for u in step.uses}

    def _fn(self, step: Step) -> Callable:
        if step.id in self.wrong:
            if step.alt is None:
                raise ValueError(f"{step.id} was marked wrong but defines no counterfactual; override a field with --set instead")
            return step.alt
        return step.fn

    # ------------------------------------------------------------------ step kinds
    def _do_think(self, step: Step, live: bool) -> None:
        parents = [(p, R_CONSUMES) for p in self.outs(step)]
        text = self._fn(step)(self._inputs(step), step.args) if live else self._recorded(step)[0]["payload"]
        ev = self.emit(step, "msg", "message", "message", "ok", text, parents, env=canonical_json(step.args))
        if not live:
            self._check([ev], step)
        self.obs[step.id] = Observed(text=text, out=[ev.seq])

    def _do_read(self, step: Step, live: bool, inserted: bool = False) -> None:
        msg_parents = [(p, R_CONSUMES) for p in self.outs(step, ("think",))]
        call = self.emit(step, "call", "tool_call", "read_file", "ok", canonical_json({"tool": "read_file", "args": {"path": step.path}}),
                         msg_parents, inserted=inserted)
        head = self.head(step.path)
        t0 = time.perf_counter()
        version_parents = [(head.writer_seq, R_VERSION)] if head.writer_seq else []
        eff = self.emit(step, "effect", "file_read", step.path, "ok",
                        canonical_json({"path": step.path, "version": head.id, "content_hash": head.content_hash}),
                        [(call.seq, R_CALL)] + version_parents, env=head.content_hash, reads=[head.id],
                        duration_ms=round((time.perf_counter() - t0) * 1000, 3), inserted=inserted)
        res = self.emit(step, "result", "tool_result", "read_file", "ok",
                        canonical_json({"ok": True, "bytes": len(head.content.encode("utf-8")), "content_hash": head.content_hash}),
                        [(eff.seq, R_RESULT)], inserted=inserted)
        if not live:
            self._check([call, eff, res], step)
        self.obs[step.id] = Observed(content=head.content, version=head.id, out=[res.seq])

    def _do_write(self, step: Step, live: bool) -> None:
        msg_parents = [(p, R_CONSUMES) for p in self.outs(step, ("think",))]
        data_parents = [(p, R_DATAFLOW) for p in self.outs(step, ("read", "test", "write"))]
        if live:
            content = self._fn(step)(self._inputs(step), step.args)
        else:
            content = [r for r in self._recorded(step) if r["sub"] == "effect"][0]["content"]
        prev = self.head(step.path) if step.path in self.files else None
        call_payload = canonical_json({"tool": "write_file", "args": {"path": step.path, "content_hash": sha256(content)}})
        call = self.emit(step, "call", "tool_call", "write_file", "ok", call_payload, msg_parents)
        self.last_write_call[step.agent] = sha256(call_payload)
        t0 = time.perf_counter()
        v = self.new_version(step.path, content, len(self.events) + 1)
        supersede_parents = [(prev.writer_seq, R_SUPERSEDES)] if prev and prev.writer_seq else []
        eff = self.emit(step, "effect", "file_write", step.path, "ok",
                        canonical_json({"path": step.path, "version": v.id, "prev": v.supersedes, "content_hash": v.content_hash}),
                        [(call.seq, R_CALL)] + data_parents + supersede_parents, env=prev.content_hash if prev else "new",
                        wrote=v.id, duration_ms=round((time.perf_counter() - t0) * 1000, 3))
        res = self.emit(step, "result", "tool_result", "write_file", "ok",
                        canonical_json({"ok": True, "path": step.path, "content_hash": v.content_hash}), [(eff.seq, R_RESULT)])
        if not live:
            self._check([call, eff, res], step)
        self.obs[step.id] = Observed(content=content, version=v.id, out=[res.seq])

    def _do_test(self, step: Step, live: bool) -> None:
        # Running the tests is a consequence of whatever the agent just did or read (its declared inputs): the previous
        # write, a message, a result. Without these edges the call would be a causal root.
        msg_parents = [(p, R_CONSUMES) for p in self.outs(step)]
        call_payload = canonical_json({"tool": "run_tests", "args": {"selector": step.args.get("selector", "all")}})
        call = self.emit(step, "call", "tool_call", "run_tests", "ok", call_payload, msg_parents)
        ws = digest(self.files)
        workspace_parents = [(v.writer_seq, R_WORKSPACE) for v in self.modified_heads()]
        if live:
            outcome, secs = run_pytest(self.files)
            dur = round(secs * 1000, 1)
        else:
            rec = [r for r in self._recorded(step) if r["sub"] == "effect"][0]
            outcome = TestOutcome(passed=sorted(n for n, r in rec["tests"].items() if r == "pass"),
                                  failed={n: m for n, m in __import__("json").loads(rec["payload"])["failed"].items()})
            dur = rec["duration_ms"]
        status = "pass" if outcome.green else "fail"
        eff = self.emit(step, "effect", "test_run", "pytest", status,
                        canonical_json({"passed": len(outcome.passed), "failed": dict(sorted(outcome.failed.items())), "workspace": ws}),
                        [(call.seq, R_CALL)] + workspace_parents, env=ws, tests=outcome.results(), duration_ms=dur, extra={"workspace": ws})
        res = self.emit(step, "result", "tool_result", "run_tests", status, outcome.payload(), [(eff.seq, R_RESULT)])
        evs, outs = [call, eff, res], [res.seq]
        if not outcome.green:
            attempt = sha256(canonical_json([self.last_write_call.get(step.agent, ""), sha256(call_payload)]))
            err = self.emit(step, "error", "error", "test_failure", "fail", canonical_json(dict(sorted(outcome.failed.items()))),
                            [(eff.seq, R_RESULT)], extra={"attempt": attempt, "call_hash": sha256(call_payload)})
            evs.append(err)
            outs.append(err.seq)
        if not live:
            self._check(evs, step)
        self.obs[step.id] = Observed(outcome={"passed": outcome.passed, "failed": outcome.failed}, out=outs)

    def _do_commit(self, step: Step, live: bool) -> None:
        parents = [(p, R_CONSUMES) for p in self.outs(step)] + [(v.writer_seq, R_WORKSPACE) for v in self.modified_heads()]
        ws = digest(self.files)
        last = self.obs[step.uses[-1]].outcome if step.uses else None
        green = bool(last is not None and not last["failed"])
        ev = self.emit(step, "commit", "commit", "git_commit", "ok" if green else "red",
                       canonical_json({"tree": ws, "tests_green": green, "message": step.args.get("message", "")}), parents, env=ws)
        if not live:
            self._check([ev], step)
        self.obs[step.id] = Observed(out=[ev.seq])
