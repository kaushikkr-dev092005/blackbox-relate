# Relate notes: what was tested, what works, what does not

Version under test: **Relate CLI and `relate-db` 1.5.0**, `@relate/relate-wasm` 1.5.0, on Windows 11, Python 3.12, Chrome 158.
Every row below was executed. The Cypher and API probes are reproducible with one command:

```bash
python scripts/probe_relate.py        # 34 probes; prints the table below; non-zero exit on an unexpected failure
```

The browser probe is `viewer/test/wasm_store_probe.mjs` (needs `npm install` in `viewer/test`, Chrome, and the Relate CLI).

## 1. Cypher constructs the causal features rely on

All **work** in 1.5.0 on a 600-event / ~1,200-edge `DERIVED_FROM` graph (millisecond timings; the machine-readable table is `docs/RELATE_PROBE.md`).

| Need | Construct | Result |
|---|---|---|
| Causal ancestors / descendants | `-[:DERIVED_FROM*1..6]->`, unbounded `-[:DERIVED_FROM*]->`, reverse `<-[:DERIVED_FROM*]-` | works; all 599 ancestors of the last event in 2 ms |
| Blame path | `shortestPath(...)`, `allShortestPaths(...)`, `ANY SHORTEST`, `SHORTEST k`, `ALL SHORTEST` | all work. Directed `*` paths and `->+` quantified paths agree |
| Path inspection | `nodes(p)`, `relationships(p)`, `length(p)`, list and pattern comprehensions | work |
| Hazard patterns | `EXISTS { ... }`, `NOT EXISTS { ... }`, `CALL { WITH e ... }` subqueries, `reduce`, `collect(DISTINCT)` | work |
| Quantified path with a filter | `((x)-[:R]->(y) WHERE ...){1,3}` | works |
| Materialising hazards and taint | `MERGE ... ON CREATE SET ... ON MATCH SET`, `SET n += $map`, `SET n:Label`, `REMOVE n:Label`, `DETACH DELETE` | work |
| File contents on the graph | 200 KB string property | works |
| Properties | list-of-string property works; **map property is refused** (`DataError`) | store structured values as JSON strings or flatten |
| Grouping by relationship property | `MATCH ()-[r:R]->() RETURN r.k, count(*)` | works |

Not available in Cypher: a SHA-256 function. Event hashes are computed in Python and stored as properties.

### 1a. Cones: use `SHORTEST 1`, not an unbounded `*` (found in Phase 2)

On the 150-event planted run, `MATCH (c:Event {kind:'commit'})-[:DERIVED_FROM*1..N]->(a)` enumerates **paths**, and the number of paths roughly doubles with each extra hop:

| N | paths | N | paths |
|---|---|---|---|
| 4 | 124 | 10 | 2,384 |
| 6 | 386 | 12 | 5,357 |
| 8 | 1,020 | 14 | 11,387 |

An unbounded `-[:DERIVED_FROM*]->` on the same graph did not return within two minutes. The same 135 ancestors come back instantly (0.00 s) from the reachability forms `MATCH p = SHORTEST 1 (t)-[:DERIVED_FROM]->+(a)` and `-[:DERIVED_FROM]->{1,40}` with `count(DISTINCT a)`. Rule for this project: **cones and blast radius use `SHORTEST 1 ... ->+`; a bounded `*1..N` is only used to test a specific pattern (stale read, depth at most 8).** `tests/trace/test_phase2.py` guards this.

## 2. Transactions

- Explicit transactions on the Python connection work: `autocommit = False`, `commit()`, `rollback()`. Rollback discards writes; reads inside a transaction see its own writes.
- A single statement is atomic: `UNWIND [2, 3, 1] AS i CREATE (:T {id: i})` against a unique constraint on `id` failed on `1` and left no rows from `2` and `3`.

## 3. Concurrency model (decides how any claim/lock feature must be built)

| Question | Answer (tested) |
|---|---|
| Two connections to one store in the same process? | **No.** The second `relate.connect` raises `storage locked`. |
| Use one connection from two threads? | **No.** Raises `ProgrammingError` (thread-affine). |
| Two **writer processes** on one store? | **No.** The second is refused (CLI exit code 5). |
| A reader beside a writer? | Yes on a **directory** store: `read_only=True` gives a snapshot as of open. `relate --read-only=live` follows the writer's commits (saw 1, then 2 after another commit). A `.rl` file cannot be read while a writer holds it. |
| Is there a write-write conflict to retry? | Not reachable: with one writer per store there is nothing to conflict with. (The Python `RelateError.retryable` exists for the HTTP/Bolt paths.) |

**Design consequence:** exactly one process owns all writes (the recorder or gateway). Anything that needs "claims" or atomic check-then-set must be a call to that process, which serialises with a lock and commits one transaction per call. This is what the existing gateway already does.

## 4. Fork (store copy)

- **Opening a store path again before closing the first connection can crash the process.** In Phase 3 a loop that re-opened `runs/gt.rl` without `close()` ended in `pyo3_runtime.PanicException: ... Python interpreter is not initialized` instead of the documented `storage locked` error. Always close connections (the code uses `try/finally`).
- Phase 3 forks by **copying the run inside the store** (`fork_run`: 0.05 s for 150 events, 238 causal edges), because several runs live in one store and lineage is itself a graph edge. Copying a closed `.rl` file or `relate clone` also work, as measured below.


- Copying a **closed** `.rl` file with the OS gives an independent store (the copy accepted a write; the original did not change).
- `relate clone SRC DEST` works on a store **while another process holds it** (`SRC` a directory with a live writer: exit 0). It reads the LSN visible at open.
- `relate clone --to-snapshot-format json` writes `graph.json`, `manifest.json` and `.relate/schema/schema.cypher`.

## 5. `relate serve`

| Surface | Result |
|---|---|
| `--bolt PORT` | Works: the official Neo4j Python driver (6.4.1) connected with `bolt://` and ran Cypher against a Relate store. **Not tested:** the Neo4j Browser web UI itself (the docs say its default allowed origins are `https://browser.neo4j.io` and `https://console.neo4j.io`; that needs internet, and I did not run it). |
| `--http PORT` | Works: `GET /` discovery document and `POST /db/neo4j/query/v2` with Basic auth. |
| `--mcp PORT` | Works over HTTP. Tools: `get_schema`, `read_cypher`, `write_cypher`; with `--read-only`, `write_cypher` is absent. |
| `relate pull` / `relate push` | **Not tested.** They need a running Neo4j or Aura instance, which this environment does not have. Any claim about them must say so. |

## 6. WebAssembly: loading a real store in the browser

**The earlier conclusion ("a raw `.rl` cannot be loaded in the browser") needs refining.** Relate's browser database stores its data in OPFS "slot" files. After an ordinary write, the OPFS store contains:

| Slot | Content |
|---|---|
| `catalog` | file table: name to slot id (`MDBOPF01` header) |
| `slot-59` | `.relate/schema/schema.cypher` |
| `slot-60` | `manifest.json` |
| `slot-61` | `graph.json` (`{"value_encoding":2,"nodes":[...`) |
| `slot-62` | the WAL header |
| `slot-63` | the WAL tail |

These are exactly the three files that `relate clone --to-snapshot-format json` writes for a directory store. Test: clone the committed recording to a JSON-codec store, write its `graph.json`, `manifest.json` and schema mirror into slots 61, 60 and 59 of a fresh OPFS store, empty the WAL tail (slot 63), and call `RelateDb.open`.

| Attempt | Result |
|---|---|
| `.rl` bytes into a slot (spike S5) | opens empty |
| Only `graph.json` into slot 61 | refused: schema mirror differs from the store's persisted schema |
| `graph.json` + `manifest.json` | refused for the same reason |
| `graph.json` + `manifest.json` + schema mirror (slot 59), WAL tail emptied | **opens.** `MATCH (n) RETURN count(n)` returned 139 and the vector `SEARCH` returned the same top hits as the native build (`INC-003` 0.75, `INC-004` 0.716) |

**What this means.** A native Relate store, exported with `relate clone --to-snapshot-format json`, can be opened in the browser by Relate WASM itself, with no Cypher replay. It relies on the **undocumented** OPFS layout of 1.5.0 (slot numbers come from the catalog; the catalog is decoded, not assumed), so it is version-pinned and guarded by a loader that falls back to the replay path (`graph.json` projection replayed with `UNWIND`) if the open fails. Both paths are labelled in the UI. Raw `.rl` bundles still cannot be loaded directly: they must be cloned to the JSON codec first.

## 7. Limits and cautions

- Relate's `SEARCH` is an exact scan (the plan shows it); fine at this size.
- `EXPLAIN` plans are on `cursor.consume().plan`.
- Only Chrome was tested for the browser parts, which matches Relate's own documentation.
- The Python `neo4j` driver is used only by `scripts/probe_relate.py` and is not a project dependency.

## 8. Decisions that follow from the tests

1. One recorder process owns all writes; agents never open the store.
2. Run state is stored in one multi-run store; a **fork** is a copy of the store (`relate clone` or file copy of a closed `.rl`) plus lineage edges.
3. Event hashes are computed in Python; the chain is verified in Python and by a Cypher check that every event's `prev_hash` equals the previous event's `hash`.
4. File contents live on `FileVersion.content` so any workspace can be reconstructed from the graph.
5. The viewer tries to open the committed store natively via OPFS slots, and falls back to JSON replay; the UI states which one is in use.

## 9. Found while building the viewers

- **A `WITH` chain through an empty aggregate returns no rows.** `MATCH ... WITH collect(x) AS a` yields one row even when nothing matched, but a later stage that has grouping keys and matches nothing yields none, and every stage after it is skipped. Compute a stored class once and aggregate it, or run separate statements.
- **`SEARCH` is an exact scan** over the indexed vectors; the `EXPLAIN` plan says so ([QUERY_PLANS.md](QUERY_PLANS.md)). Fine at this size; do not read it as an approximate index.
- **`relate clone --to-snapshot-format json`** writes `graph.json`, `manifest.json` and `.relate/schema/schema.cypher`. Written into the slots of an OPFS store and opened with `RelateDb.open("opfs://name")`, they give the browser the real store, in about 280 ms for 1,793 nodes and 9,227 relationships versus about 600 ms to replay the same graph with `UNWIND`. The WAL slot must hold the 8-byte header `MDBWAL01` (zero bytes fails with "truncated WAL magic"). Version-pinned to 1.5.0.
- **Re-opening a store path in the same process without closing the first connection** can abort the interpreter (`PanicException ... interpreter is not initialized`). Always close.
- **Bolt.** `relate serve --bolt` works with the `neo4j` Python driver 6.4.1. The Neo4j Browser web UI and `relate pull` / `push` were not tried (no Neo4j instance here).
