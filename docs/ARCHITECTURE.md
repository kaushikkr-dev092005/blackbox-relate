# Architecture

This is how the pieces fit and why each decision was made. Every decision is backed by something that was run; the evidence is in [`SPIKES.md`](SPIKES.md).

## Processes

```
 investigator      patcher       verifier         3 separate OS processes (scripted policies)
        \             |            /
         \   MCP, streamable HTTP, bearer token
          v           v           v
   +------------------------------------------------+
   |  Blackbox gateway (ONE process, the only writer)|
   |  - relate-db embedded (Python)                  |
   |  - one dedicated database thread                |
   |  - write lock + global monotonic seq            |
   |  - guard: STALE_BASE, INVARIANT_BREACH          |
   |  - read_cypher: read-only, 100-row cap          |
   +------------------------+-----------------------+
                            | in-process
                            v
                   runs/live/  (directory store)
                            | relate clone
                            v
                   stores/demo-flight.rl  --export-->  demo-flight.graph.json
```

**One writer, many agents.** Relate allows one writer process per store (documented, and confirmed: a second opener gets `storage locked`, CLI exit code 5). So agents never open the store. They call the gateway, which is the only process that does. The accurate description is *N agent processes, one transactional writer*. The project does not claim concurrent writes to one file, and it does not claim ACID across processes.

**Why the gateway has one database thread.** The Python `relate` connection is thread-affine. All store access is submitted to a single-thread executor, so a read can never interleave with a write transaction.

**Write path.** Every write tool takes the writer lock, assigns `seq = head + 1`, and commits as **one explicit transaction** (`autocommit = False`, `commit`, `rollback` on any error). `seq` only advances after a successful commit, so it is gapless. `record_test_run` and the guard run pytest while holding the lock, so a test run always sees a consistent working tree and the stale-base check and the file write cannot be separated.

**Read path.** `read_cypher` runs inside a transaction that is always rolled back, after a keyword check, and fails if the result summary shows any write counter. Results are capped at 100 rows with an explicit `truncated` flag.

## The guard (`blackbox/gateway.py: propose_edit`, `blackbox/queries.py`)

1. **`STALE_BASE`**: reject if any `MODIFIED` edge on this symbol has `seq > base_seq`. Records `CONFLICTS_WITH {kind, base_seq, current_seq}`.
2. **Validate** the replacement: it must parse and be exactly one definition with the same name (`blackbox/edits.py` locates symbols by AST, not by stored line numbers, because earlier edits shift lines).
3. **Blast radius**: `MATCH p = (s:Symbol {id: $id})-[:CALLS]-{0,3}(n:Symbol)`, taking `min(length(p))` per symbol (note: counting hops *after* joining to the invariant would count the `PROTECTS` hop too), then every active `Invariant` protecting any of them.
4. **Test selection**: the invariants' tests plus the tests that `COVERS` the symbol. Graph-selected, not the full suite.
5. **Dry run** on a scratch copy of the working tree with the edit applied, only the selected tests, with a timeout.
6. If an invariant test fails: reject as `INVARIANT_BREACH`; record `BLOCKED_BY {hops, failing_test, path, explanation}` and the step. Otherwise write the file and record `MODIFIED {before_hash, after_hash}`.

Every proposal is persisted, accepted or rejected, with a `PROPOSED` edge to its symbol. Rejections are graph data. A rejected edit is never recorded as `MODIFIED`, and `verify` checks that.

## Graph schema

Schema version 1. Every node has a string `id` (a unique constraint per label); nothing depends on internal ids. Everything written during a run carries `seq`. The world at time `t` is everything with `seq <= t`; structure has `seq = 0`.

| Group | Nodes and relationships |
|---|---|
| Structure (seq 0) | `(File)-[:CONTAINS]->(Symbol {qname, kind, signature, file, line_start, line_end, body_hash})`, `(Symbol)-[:CALLS {count, resolution}]->(Symbol)`, `(TestCase {nodeid, name})-[:COVERS]->(Symbol)` |
| Execution | `(Agent)-[:EXECUTED]->(Step {seq, ts, action, outcome, summary, detail, embedding})-[:IN_RUN]->(Run)`; `(Step)-[:INSPECTED \| :PROPOSED \| :MODIFIED]->(Symbol)`; `(Step)-[:RAN]->(TestRun)-[:FAILED]->(TestFailure {error_msg, stack, stack_embedding})-[:FAILURE_OF]->(TestCase)` |
| Reasoning | `(Step)-[:HYPOTHESIZED]->(RootCause {text, confidence})-[:EXPLAINS]->(TestFailure)`; `(Step)-[:LOCKED]->(Invariant {statement, test_nodeid, locked_by, active})-[:PROTECTS]->(Symbol)` |
| Guard | `(Step {outcome: 'rejected'})-[:BLOCKED_BY {kind, hops, failing_test, path, explanation}]->(Invariant)`; `(Step)-[:CONFLICTS_WITH {kind: 'STALE_BASE', base_seq, current_seq}]->(Step)` |
| Memory | `(HistoricalIncident {title, signature, fix_summary, kind, symbol_kind, embedding, synthetic: true})`; `(TestFailure)-[:SIMILAR_TO {score}]->(HistoricalIncident)` |
| Housekeeping | `Meta {id: 'seed'}` records counts and the call-resolution histogram, including unresolved calls |

`PROPOSED` is an addition to the original plan so that rejected edits attach to the symbol they targeted.

### Structure extraction

`blackbox/astgraph.py` parses the target with `ast`. Call resolution is deliberately conservative and every edge records how it was resolved (`direct`, `module`, `self`, `class`, `unique-method`). Calls that cannot be mapped to a project symbol are counted as external (builtins, other libraries) or unresolved, on `Meta`, never dropped silently. `COVERS` comes from real per-test coverage: `blackbox/_covrun.py` runs the suite under coverage.py with one dynamic context per pytest node id, and lines are mapped to the innermost symbol.

## Embeddings

A deterministic, zero-key feature-hashing embedding (`blackbox/embedding.py`): lowercased `[a-z0-9]` tokens, token bigrams and character trigrams, hashed with FNV-1a into 256 buckets with a hash-derived sign, L2-normalised, rounded to 6 decimals. A JavaScript twin (`viewer/embedding.js`) gives exactly the same vectors (checked against shared test vectors including accents, CJK and emoji), so typing a query in the browser matches what Python stored. It measures shared words, not meaning, and Relate's `SEARCH` is an exact scan; both are stated in the README.

## Export and the browser

`export` reads every node and relationship into `blackbox-graph/1` JSON (vectors as `{"$vector": [...]}`, endpoints as `[label, id]`) with a SHA-256 canonical checksum. `replay_graph_json` rebuilds it into any Relate store with batched `UNWIND` statements (labels and relationship types cannot be parameters, so statements are generated per label and per type). `verify` proves export then replay into `:memory:` reproduces counts and checksum.

A raw `.rl` cannot be loaded in the browser (spike S5), so the guard viewer replays this JSON projection (the causal viewer opens the store through Relate's snapshot codec, see Act 2). Relate WASM lives only in a dedicated module worker (`viewer/worker.js`); the page talks to it by message passing. The worker tries a durable OPFS store and falls back to memory, and says which in the UI badge.

Every view of the viewer is a Cypher query in that worker: the slider computes `seq <= t` node and edge sets, edit/rejection/protection markers are three more queries, the guard moment, causal chain and query bar run the same Q1 to Q5 text that Python tests (`viewer/queries.json` is generated from `blackbox/queries.py` and a test checks it is current).

## Agents

Three scripted policies, each a separate OS process, started together by `demo`. A policy is `Policy(role, description, run)`; `run(client)` uses only the gateway's MCP tools. The investigator, patcher and verifier coordinate through the graph: the patcher polls `read_cypher` for a root cause with confidence >= 0.7, the verifier for an accepted `MODIFIED` step. Outcomes are deterministic; timing is genuinely concurrent. There is no LLM mode.

## Files

| Path | Role |
|---|---|
| `blackbox/gateway.py` | single writer, tools, guard |
| `blackbox/mcp_server.py` | MCP over HTTP with a bearer token, or stdio |
| `blackbox/queries.py` | Q1 to Q5 and the guard's queries |
| `blackbox/seeder.py`, `astgraph.py`, `_covrun.py` | structure graph from AST and per-test coverage |
| `blackbox/export.py`, `verify.py`, `replay.py` | export/replay, assertions, timeline |
| `blackbox/agents/` | the policies and their registry |
| `viewer/` | static viewer |

## Act 2: the causal event graph (`blackbox/trace/`)

Act 1 (above) prevents a regression while agents run. Act 2 explains a run afterwards. It has its own schema ([SCHEMA.md](SCHEMA.md)) and its own store, `stores/trace.rl`, holding several runs (every id is prefixed with its run id).

- **One engine records and replays** (`engine.py`). Recording executes every scripted step for real (file operations, `pytest`) and writes events with `DERIVED_FROM` edges whose `rule` says why they exist ([CAUSALITY.md](CAUSALITY.md)). Replay executes only the tainted steps and reuses recorded events keyed by input hash; an untainted event whose inputs changed raises `ReplayLeak`, which means the graph missed an edge. Replay is therefore a completeness test of the graph.
- **Everything analytic is Cypher** over that store: cones with `SHORTEST 1` (an unbounded `*` enumerates paths and does not finish; [RELATE_NOTES.md](RELATE_NOTES.md) 1a), hazard detectors, taint, diff, waste ([QUERIES.md](QUERIES.md)). Python orchestrates and prints.
- **Integrity.** Each event's `hash = sha256(canonical_json(core fields) || prev_hash)`. `verify` finds the first broken event. Run heads are pinned in `stores/trace.pins.json`. Tamper-evident, not tamper-proof ([SCHEMA.md](SCHEMA.md#integrity-phase-4)).
- **Build.** `scripts/build_trace_store.py` records `planted` and `control` for real, derives the three counterfactuals with the same CLI operations a user would run, stores hazards and waste classes, verifies every chain and writes the pins.
- **Viewer data.** `scripts/export_viewer_data.py` runs `relate clone --to-snapshot-format json` on the store and writes `viewer/data/native/` (the store itself), `trace.graph.json` (a fallback projection), `questions.json` and a manifest with hashes; `tests/trace/test_viewer_data.py` fails if any of it drifts.
- **Browser.** `viewer/trace-worker.js` writes the three snapshot files into the slots of an OPFS store (found by decoding the store's catalog, not by assuming numbers) and opens it with `RelateDb.open`, so the page queries the committed store itself. If that fails it replays the JSON projection and the badge says so. This depends on the OPFS layout of `@relate/relate-wasm` 1.5.0, which is not a documented API ([RELATE_NOTES.md](RELATE_NOTES.md) 6).

### The two viewers

`viewer/index.html` (act 1) draws the guard recording as an isometric workflow (`iso.js`, inline SVG, one slab per step, a gate and prism where the guard rejected) with Cytoscape for the code graph. `viewer/trace.html` (act 2) draws the event graph with Cytoscape and the panels described in the README. Both share one design system (`style.css`), both keep Relate in a dedicated worker, and neither needs a bundler or the network. Asset URLs are stamped with a content hash when the Pages site is built (`scripts/build_site.py`) because GitHub Pages caches every file for ten minutes.
