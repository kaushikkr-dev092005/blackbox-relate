# Audit (Phase 0, 7 Dec 2026)

## What exists (commit `a987aeb`, 76 tests passing, CI green on Linux, macOS and Windows)

A **guard-centred demo**: a single-writer gateway (`blackbox/gateway.py`) embeds Relate; three scripted agent processes call it over MCP; a graph-backed guard (`STALE_BASE`, `INVARIANT_BREACH`) rejects a bad edit; the run is cloned to `stores/demo-flight.rl` and projected to `graph.json` for a static WASM viewer (live at the Pages URL). 10 recorded steps, `verify` (12 checks), queries Q1 to Q5, `export`, a viewer with time slider, guard moment, causal chain (Q3) and query bar.

## Graph schema as actually implemented

Nodes (139): `Symbol` 48, `TestCase` 40, `File` 14, `HistoricalIncident` 12 (synthetic), `Step` 10, `TestFailure` 4, `Agent` 3, `Invariant` 2, `RootCause` 2, `TestRun` 2, `Run` 1, `Meta` 1. Relationships (410): `COVERS` 247, `CALLS` 52, `CONTAINS` 48, `EXECUTED`/`IN_RUN` 10 each, `EXPLAINS` 8, `SIMILAR_TO` 8, `INSPECTED` 6, `FAILED`/`FAILURE_OF`/`BLOCKED_BY`/`PROPOSED`/`RAN`/`PROTECTS`/`LOCKED`/`HYPOTHESIZED` and `MODIFIED` 1 to 4 each. The unit is a coarse tool call (**`Step`**), the code graph is by symbol (**`Symbol`**, **`CALLS`**), and there are **no file versions, no per-event read/write edges and no `DERIVED_FROM`**.

## Gaps against the new spec

| Spec item | State |
|---|---|
| `Event`, `FileVersion`, `READ`, `WROTE`, `SUPERSEDES`, `DERIVED_FROM`, `NEXT`, `TRIGGERED` | absent |
| Hundreds of events, 3+ agents on overlapping files | 10 steps, no file-level overlap |
| Planted stale-read race, hallucinated API, doom loop; clean control run | absent (the demo has one rejected edit) |
| `blame`, `hazards`, `fork`, `intervene`, `taint`, `replay` (executors), `diff`, `waste` | absent |
| Hash chain and tamper test | absent |
| `verify_all` gate, "Ask the graph" panel, fork split-view, waste heatmap | absent |
| Docs: SCHEMA, CAUSALITY, QUERIES, REPLAY, DEMO_SCRIPT | absent |

## Name collisions to resolve

- `python -m blackbox replay` today prints the recorded **timeline**; the spec's `replay <fork>` re-executes. **Decision:** rename the old command to `timeline` and give `replay` the new meaning.
- `python -m blackbox verify` today asserts facts about the **guard** recording; the spec wants hash-chain verification. **Decision:** `verify` detects the store type (`Event` nodes: chain and trace invariants; `Step` nodes: the existing 12 checks) and `verify --all` runs both.
- `make verify` does not exist on stock Windows, and this project must not depend on bash. **Decision:** the gate is `scripts/verify_all.py` (cross-platform); a `Makefile` target and `scripts/verify_all.sh` are one-line wrappers around it.

## Decisions and assumptions (proceeding on these)

1. **Keep what works.** The guard demo stays as "act 1: prevent". The new causal analysis is a separate package, `blackbox/trace/`, with its own store (`stores/trace.rl`, multiple runs in one store) and the `Event` model. No existing schema, query or test is rewritten.
2. **Real agents are not possible here.** There is no LLM access or API key in this environment, and the rules require an offline, deterministic demo. So the "recorded run" is **scripted agents executing for real**: real file reads and writes on a copy of `demo-target`, real `pytest` runs, real wall-clock durations, real content hashes. What is authored is each agent's decisions and message text. The docs say this on the first screen; nothing is presented as LLM output.
3. **No fabricated cost data.** Scripted agents have no tokens or dollars, so those fields are **not recorded**. The waste score uses only what is measured: events, tool calls, duration, payload bytes.
4. **The recorder and the replay engine are the same code.** A scenario is a deterministic program of steps; the original recording is "execute every step", and a replay is "execute only the tainted steps and reuse recorded results for the rest". This makes "no intervention gives an identical store" a testable property.
5. **Causality is declared or inferred from data flow, never proven.** Rules and limits go in `docs/CAUSALITY.md`.
6. **Browser.** `docs/RELATE_NOTES.md` section 6 shows a native store can be opened by Relate WASM through OPFS slots (undocumented layout, version-pinned, guarded, with the JSON replay as fallback). The viewer will state which path is active.
7. **Cut order.** Phase 5 (live MCP) goes first. The existing gateway already is an MCP front end with a serialising writer, which covers the concurrency model; new MCP tools are optional.
8. **Relate version** stays pinned at 1.5.0 (CLI, `relate-db`, WASM).

## Risks

- **Scope against four days.** Mitigated by building the engine once (recorder = replay) and by the cut order above.
- **Scripted data can look contrived.** Mitigated by planting failure modes whose detection is a graph query over recorded data flow (not a flag the scenario sets), a clean control run that must yield zero hazards, and a false-positive test.
- **Undocumented OPFS layout** may change between Relate versions: guarded and pinned.
- **`relate pull`/`push` are untested** (no Neo4j instance here); the docs will not claim them.
- **Only Chrome tested** for the viewer.
- **README and docs must not outrun the data**: every number in them is produced by a command (`scripts/build_readme.py` pattern, extended).
