# Trace schema (`blackbox-trace/1`)

The causal graph of recorded multi-agent runs. It lives in `stores/trace.rl` (several runs in one store; every id is prefixed with its run id) and is separate from the guard recording `stores/demo-flight.rl` ([ARCHITECTURE.md](ARCHITECTURE.md)).

```mermaid
flowchart LR
  Run((Run)) -->|HAS_EVENT| E[Event]
  Run -->|FORKED_FROM at_seq| Run2((Run))
  A((Agent)) -->|PERFORMED| E
  E -->|NEXT| E
  E -->|"DERIVED_FROM {rule}"| E
  E -->|READ| FV[FileVersion]
  E -->|WROTE| FV
  FV -->|SUPERSEDES| FV
  F[File] -->|HAS_VERSION| FV
  E -->|"TRIGGERED {result}"| T[Test]
  E -.->|"STALE_READ / CLOBBERED (materialised by hazards)"| E
  L[Loop] -.->|REPEATS| E
```

## Nodes

| Label | Key properties |
|---|---|
| `Run` | `id`, `kind` (`recorded`, `control`, `fork`), `scenario`, `description`, `events`, `head_hash` (the hash-chain head), `started` |
| `Agent` | `id` = `<run>:<name>` |
| `Event` | `id` = `<run>:<seq>`, `run`, `seq` (global order), `kind`, `agent`, `step`, `ekey` (`<step>#<part>`: the stable key a replay and a diff align on), `name`, `status`, `payload`, `payload_hash`, `input_hash`, `payload_bytes`, `ts`, `duration_ms`, `hash`, `prev_hash`, and for errors `attempt`, `call_hash`; for test runs `tests` (JSON `{nodeid: pass/fail}`) |
| `File` | `id` = `<run>:<path>`, `path`, `run` |
| `FileVersion` | `id` = `<run>:<path>@v<n>`, `path`, `version_no`, `content` (the full text, so any workspace can be rebuilt), `content_hash` |
| `Test` | `id` = `<run>:<nodeid>`, `nodeid` |

`Event.kind` is one of `message`, `tool_call`, `tool_result`, `file_read`, `file_write`, `test_run`, `commit`, `error`. A scripted *step* expands into several events (for example `read` = `tool_call`, `file_read`, `tool_result`); `ekey` identifies the part.

**Not recorded: tokens and cost.** The agents are scripted, so there are none. Rather than invent them, events carry only measured fields: `duration_ms` (wall time of the file operation or the test run), `payload_bytes`, `payload_hash`. The waste score uses those.

## Relationships

| Type | Meaning |
|---|---|
| `HAS_EVENT` | run to event |
| `NEXT` | event to the event with `seq + 1` (global order) |
| `PERFORMED` | agent to event |
| `DERIVED_FROM {rule, structural}` | **the causal edge**: the source event consumed the output of the target (earlier) event. `rule` says why; [CAUSALITY.md](CAUSALITY.md) defines each. `structural: true` marks ordering-only edges (`supersedes`) that do not carry data |
| `READ`, `WROTE` | event to the `FileVersion` it observed or produced |
| `SUPERSEDES` | a file version to the version it replaced |
| `HAS_VERSION` | file to its versions |
| `TRIGGERED {result}` | a `test_run` event to each test it ran, with `pass` or `fail` |
| `FORKED_FROM {at_seq}` | fork run to its parent run (Phase 3) |
| `STALE_READ`, `CLOBBERED`, `Loop -[:REPEATS]->` | materialised by `blackbox hazards` (Phase 2) |

## Integrity (Phase 4)

Each event stores `prev_hash` and `hash = sha256(canonical_json(core fields) || prev_hash)`; `Run.head_hash` is the last event's hash. The canonical JSON is UTF-8, keys sorted, separators `,` and `:`, no ASCII escaping. The core fields are `run, seq, kind, agent, step, ekey, name, status, payload_hash, parents (sorted seq list), reads (sorted), wrote`. Timing (`ts`, `duration_ms`) is a measurement, not content, and is deliberately excluded so that re-running a deterministic scenario reproduces the same chain.

## Constraints and indexes

`id` is unique per label. Indexes on `Event(run)` and `Event(ekey)`.

## Counts (the committed store)

`python -m blackbox counts planted` and `counts control` run the acceptance Cypher; `tests/trace/test_phase1.py` pins the exact numbers.
