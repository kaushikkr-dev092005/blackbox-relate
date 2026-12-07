# Causality: how `DERIVED_FROM` edges are created, and what they do not prove

**An edge `a -[:DERIVED_FROM]-> b` means: "`a` consumed the output of `b`" as far as the recorded data flow shows.** It is inferred from declared and observed data flow. It is **not** a proof that `b` caused `a`, and a missing edge does not prove independence. Everything the blame, hazard, taint and replay features say is a statement about this graph.

## The rules

Each edge carries the rule that created it (`DERIVED_FROM.rule`). The engine (`blackbox/trace/engine.py`) is the only place edges are created.

| Rule | Created when | Example | Source of the information |
|---|---|---|---|
| `consumes` | an agent's message, tool call or commit follows results it had in context: the step declares `uses=[...]` and the edge goes to the result and error events of each used step | a message summarising a test run; a `read_file` call issued after a plan message; a test run issued right after a write | **declared by the step** (the scenario author); see limits |
| `call` | an effect (file read, file write, test run) is caused by its tool call | `file_read` to its `tool_call` | observed |
| `result` | a tool result or error reports an effect | `tool_result` to `file_read`; `error` to the failing `test_run` | observed |
| `dataflow` | a file write's content was computed from an earlier observation: edge to the result of each used read, test or write | ada's write of `lineitem.py` to ada's read of `lineitem.py` | **declared by the step** |
| `version` | a read observed a file version that was written by an earlier event in the run | ben reads `report.py` after cy rewrote it: edge to cy's `file_write` | **observed** (the version id comes from the store of file versions) |
| `workspace` | a test run or commit saw the workspace: edge to the `file_write` that produced the current head version of every file modified so far | a test run depends on every modified file | **observed** (what the workspace contained) |
| `supersedes` | a write replaced a version produced by an earlier write: edge to that earlier write. `structural = true`: it records overwrite ordering, it is not data flow | ada's `lineitem.py@v2` replaced ben's `@v1` | observed |

`NEXT` (global order) and `PERFORMED` are not causal edges.

## Why each rule is the way it is

- A **read** is the pivotal event for the hazards. The write that produced the version it saw is recorded (`version`), which is what makes "this agent read a version that was already superseded" a pure graph question.
- A **test run** depends on every modified file (`workspace`), because the outcome is a function of the whole tree. That is a sound over-approximation: it can add edges that did not matter, never drop one that did. It also makes "which write broke this test" return several candidates, which is why `blame` ranks candidates instead of naming one cause.
- **Replay doubles as a completeness test.** During a replay, an untainted event is reused only if its input hash is unchanged. If an event the graph judged unaffected would have had different inputs, replay raises `ReplayLeak`: a missing edge. `tests/trace/test_replay.py` runs an intervention on the recording and requires that no leak occurs.

## Known limits (stated so nobody over-trusts the graph)

1. **Declared data flow.** `consumes` and `dataflow` come from what each scripted step says it uses. A real LLM agent does not report which of its context influenced an action. For a recorded real agent the honest rule would be "everything in the context window", which over-approximates heavily. This project does not claim to have solved that.
2. **Scripted agents.** The recorded run is executed by deterministic scripted agents (no language model). The agents' decisions and message text are authored; the file operations, file versions, `pytest` runs, durations and hashes are real. The failure modes are planted. What the graph demonstrates is the analysis, not the behaviour of any model.
3. **Over-approximation.** `workspace` edges, and any single agent's context, include inputs that may not have mattered. Cones are upper bounds of influence, not of necessity.
4. **Hidden state.** Influence that does not pass through a recorded event (an agent's memory across tasks, files outside the workspace, the network) is invisible.
5. **Ordering is not causation.** `NEXT` and `supersedes` are ordering facts. Only data-flow rules mean "used the output of".
6. **Wall-clock is not part of the chain.** `ts` (the real UTC time each event was recorded) and `duration_ms` (measured) are stored but excluded from the hashes, so re-running the scenario reproduces the same chain while the timestamps differ.
