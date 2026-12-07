# Spikes (run 7 Dec 2026 environment: Windows 11, Python 3.12.10, Node 26, Chrome 158)

Versions: relate CLI 1.5.0 (installer verified its SSHSIG signature), `relate-db` 1.5.0 (PyPI), `@relate/relate-wasm` 1.5.0 (npm). Scripts live in `spikes/`.

## S1 Install
Downloaded `install.ps1`, read it (signed SHA256SUMS chain, installs to `%LOCALAPPDATA%\Programs\relate`, edits user PATH), then ran it from the file. `relate --version` prints `Relate v1.5.0`. `relate skill install` copied the skill into seven agent skill directories under the home directory (`.claude`, `.cursor`, `.copilot`, `.gemini`, `.codex`, `.config/opencode`). `relate agent-context` is short (command list, flags, exit codes). Fetched `docs/llms.txt` and `cookbook/llms.txt`. The skill's references, the vector search guide and the read-only guide are the syntax source from here on. **Decision:** none needed. A new terminal is required for PATH on Windows; during the spikes PATH was extended in-session.

## S2 Python embedding
`relate.connect("x.rl")` creates a single file. 1,000 nodes via one `UNWIND ... CREATE` and 3,000 relationships via one `UNWIND ... MATCH ... CREATE` took 0.08 s total. Reopen showed 1000 and 3000. **The Python API has explicit transactions**: `conn.autocommit = False`, then `commit()` / `rollback()`; rollback was verified to discard a write. A second `relate.connect` on a held `.rl` raises `OperationalError: storage locked`. A read-only connection to a `.rl` held by a writer fails in the CLI (exit 5) but succeeded from Python once the writer had closed. Connections are thread-affine. **Decision:** the gateway uses explicit transactions for every guarded write, and runs all store access on one dedicated thread (thread affinity), with a lock around it.

## S3 Vector
Working syntax (verified; `SEARCH` clause, not the older `db.index.vector.queryNodes`):
``
CREATE VECTOR INDEX inc_emb IF NOT EXISTS FOR (i:Inc) ON (i.embedding) WITH [i.kind]
  OPTIONS {indexConfig: {`vector.dimensions`: 8, `vector.similarity_function`: 'cosine'}}
MATCH (i:Inc)
SEARCH i IN (VECTOR INDEX inc_emb FOR $q WHERE i.kind = 'even' LIMIT 2) SCORE AS score
OPTIONAL MATCH (i)-[:FIXED_BY]->(f)
RETURN i.id, score, f.id ORDER BY score DESC
``
Vectors are stored with `vector($list, N, FLOAT32)`. The query vector may also be a stored list property (`FOR t.e`), which is what Q4 needs for `stack_embedding`. The pre-filter may only name properties listed in the index's `WITH [...]`. Scores are rebounded cosine in [0,1] (orthogonal = 0.5). Search is an exact scan, not ANN; say so in the README. It also works inside the WASM build.

## S4 Paths
All of these ran: `-[:CALLS]-{1,3}` (undirected quantified), `-[:CALLS*1..3]-`, `(s)(()-[:CALLS]-()){1,3}(n)`, `ANY SHORTEST ... -[:CALLS]->+`, `shortestPath((a)-[:CALLS*]-(b))`. `EXPLAIN` runs and returns an empty row set; the plan is on the cursor summary (`cur.consume().plan`) in Python. **Decision:** Q1/Q2 use `-[:CALLS]-{1,k}`. Plans are captured from `consume().plan`.

## S5 Browser (critical)
Static page + dedicated module worker importing `@relate/relate-wasm` 1.5.0, replaying 200 nodes and 600 relationships with parameterised `UNWIND` into `new RelateDb()`, then a quantified-path query and a vector `SEARCH`: all correct in headless Chrome 158. Python's `http.server` serves the wasm as `application/wasm`; no COOP/COEP headers needed. **Stretch (raw `.rl` in the browser): fails.** The OPFS store is an internal layout (`catalog` file with magic `MDBOPF01`, 64 `slot-NN` files, WAL magic `MDBWAL01`, JSON snapshot) rather than the `.rl` container, and there is no documented import. Writing `.rl` bytes into `slot-00` and calling `RelateDb.open` opened an empty store. **Decision:** the viewer loads `*.graph.json` by replay. The README must not claim `.rl` loading in the browser. OPFS persistence of the replayed graph stays an optional extra. The docs list only Chrome as checked.

## S6 Modes and tooling
(a) `--read-only=live` works on a **directory** store while another process writes (a live follower saw the writer's state and a later snapshot saw the new commit). Docs and CLI refuse it on a `.rl` (exit 1) and a `.rl` held by a writer rejects any other CLI opener with exit 5. **Decision:** the live run uses a directory store (`runs/live/`), the gateway is the only writer, and the final artifact is `relate clone runs/live stores/demo-flight.rl`. (b) `relate clone` directory to `.rl` and back both exit 0 and preserve data. (c) `relate serve --read-only --mcp stdio --database x.rl` completes the MCP handshake and lists exactly `read_cypher` and `get_schema` (no `write_cypher`); `read_cypher` returned the right count.

## Other facts learned
- A unique constraint cannot coexist with a plain index on the same label and property; use `CREATE CONSTRAINT ... REQUIRE s.id IS UNIQUE` alone, or an index alone.
- `coverage` 7.18.0; `pytest` 9.1.1.
- `npm` is blocked by PowerShell execution policy on this machine; use `npm.cmd`.

## M2 findings
- **MCP SDK pin.** `pip install mcp` pulled 2.3.0, a new major with a different server API (`MCPServer`, `httpx2`). I pinned `mcp==1.30.0` (the `FastMCP` API and `streamablehttp_client`). Bearer auth is a small ASGI middleware around `streamable_http_app()`; uvicorn runs in a background thread.
- **Windows event loop.** uvicorn's default Proactor loop prints `ConnectionResetError` tracebacks whenever a client socket closes. Passing `loop="none"` and setting the selector policy before the thread starts removes them. Agents set the same policy.
- **`length(p)` over a path that continues past `n`** counts every hop. For hop counts use `MATCH p = (s)-[:CALLS]-{0,k}(n) WITH n, min(length(p)) AS hops` and join invariants afterwards.
- **Transactions.** `conn.autocommit = False` + `commit()`/`rollback()` is used for every write tool; reads run with `autocommit=False` and are always rolled back, plus a keyword check and a write-counter check, so `read_cypher` cannot change the graph. A transaction sees its own writes.
- **Live follow verified.** A `relate --read-only=live` process saw the gateway's writes on a directory store; a second `relate` writer got exit 5. The committed `.rl` is made by `relate clone` after the gateway closes the directory store.
- **Working copy.** `demo` edits `runs/work/demo-target`, a git-ignored copy; `demo-target/` is the pristine, committed source (the earlier separate `demo-target.orig/` was dropped).
## M3 findings
- **`SEARCH` is an exact scan.** The Q4 plan is `NodeByLabelScan [(h:HistoricalIncident), SEARCH]`; Relate's docs say the vector index is metadata and top-k is an exact scan with a bounded heap. The README says "exact, not ANN".
- **The deterministic embedding measures shared words, not meaning.** On the demo failures the rounding incidents score 0.66 to 0.91 (rebounded cosine) and unrelated ones about 0.46, so recall works for the demo, and the README says what it is. The link threshold for `SIMILAR_TO` is 0.6.
- **Query-vector expressions.** `SEARCH ... FOR tf.stack_embedding` (a stored property of a matched node) works, which is what lets one statement go failure -> nearest incidents -> covered symbols.
- **`WHERE` after `OPTIONAL MATCH`** that references a `SEARCH`-bound variable (`s.kind = h.symbol_kind`) works.
- **Python/JS embedding parity** is exact (max abs difference 0) on 20 shared vectors, including accents, CJK, emoji and the Kelvin sign, and on 8 FNV-1a hashes.
- **Export/replay** of the 139-node, 410-relationship recording into `:memory:` reproduces counts and a SHA-256 canonical checksum. Vector properties travel as `{"$vector": [...]}` and are rebuilt with `vector(list, 256, FLOAT32)`; replay re-creates the vector index so Q4 works on a replayed graph.
- **`verify` can fail.** Five tampering tests (delete a step, drop the guard edge, mark a rejected edit modified, fail the last run, unmark a synthetic incident) each turn it red.
## M4 findings (viewer)
- **No bundler, vendored dependencies.** `viewer/` is native ES modules. Relate WASM 1.5.0 and Cytoscape 3.35.0 are committed under `viewer/vendor/` with licenses, upstream URLs and SHA-256 hashes in `VENDOR.md`; `tests/test_viewer_vendor.py` re-hashes them. Cytoscape's `.mjs` build is stored byte-identical as `.js` because some OS MIME registries mislabel `.mjs`.
- **Relate lives only in a dedicated module worker** (`viewer/worker.js`); a test asserts `RelateDb` is not defined on the page thread. The page talks to it with a small request/response RPC.
- **WASM result shapes.** Rows are column-keyed objects; `RETURN n` gives `{kind, id, labels, properties}` (the `id` is the internal id, so the viewer uses `properties(n)` and its own string ids); vectors arrive as `{type, dim, values}`; booleans, lists and quantified-path results behave as in Python. The WASM `SEARCH` returned the same Q4 scores as the Python build (INC-001 0.751, INC-003 0.75).
- **Storage.** The worker tries `opfs://blackbox`; if OPFS is missing, or another tab already holds it (`storage locked`), it falls back to an in-memory store and the badge says why. Reopening the same recording reuses the OPFS store (keyed by the SHA-256 of the graph.json text, kept in `localStorage`, plus a node/relationship count check) instead of replaying. `?opfs=0` forces the in-memory path. A bug found by a test: after the lock fallback the worker overwrote the failure reason with "OPFS not requested"; fixed.
- **MIME handling.** `python -m http.server` served `.wasm` as `application/wasm` and `.js` as JavaScript on this machine. A server that labels `.wasm` as `application/octet-stream` still works: Relate falls back to `WebAssembly.instantiate` and logs one warning. For machines whose registry mislabels `.js`, `python -m blackbox viewer` forces the types.
- **Not claimed.** Only Chrome was tested (Relate's docs also list only Chrome). A raw `.rl` cannot be opened in the browser (S5); the viewer reads the `graph.json` projection that `export` writes from the `.rl`.
- **Direction in paths.** `BLOCKED_BY.path` is an ordered id list, not edge directions. The first version of the Guard panel printed "round_money calls convert", which is backwards; the viewer now reads the direction from the CALLS edges in the graph.
- **Test flakiness found and fixed:** a browser check could read the previous query's result table; the test now clears the results area before each run (6 of 6 repeated runs pass).

## M5 findings
- **CI found a wrong claim.** `pyproject.toml` said Python >= 3.10, but the pinned `coverage 7.18.0` requires >= 3.11; the Ubuntu 3.10 job failed at `pip install`. The floor is now 3.11 and CI tests 3.11 and 3.12.
- **Cross-platform.** GitHub Actions runs the full flow (target checks, `verify`, tests, a fresh `demo`) on Ubuntu, macOS and Windows, plus the viewer in Chrome on Ubuntu. A pinned, signature-verified Relate CLI is installed by `scripts/install_relate_ci.py` (SSH signature on `SHA256SUMS`, the signed version header, and the binary's SHA-256, as in Relate's CI guide).
- **The clean-clone test found a real defect.** The README embedded the recording's checksum, which changes whenever `demo` regenerates the store (steps carry timestamps), so `pytest` failed after `demo`. The volatile hash is now masked in the generated README.
- **`INC-001` reword result (measured, not tuned).** Rewritten as a different module and function with its own identifiers (a test enforces zero shared identifiers), it ranks 4th or 5th of 12 against the demo's failures, behind `INC-002` to `INC-004`, which reuse the demo's identifiers. The embedding is lexical; this is not evidence of semantic similarity, and the README says so.
- **`pytest` printed the author's site-packages path** in a deprecation warning, so the MCP client was moved to `streamable_http_client`. `doctor` now abbreviates the home directory.
- **Personal data.** A test scans every tracked text file and the binary `.rl` for local paths, home directories and e-mail addresses (demo fixtures use `example.com`).
- **`demo-flight.relate`.** The artifact is `demo-flight.rl`; `.relate` is not a Relate extension (S1).
