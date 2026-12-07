# Blackbox.relate

**A flight recorder and causal time-machine for multi-agent coding runs, built on [Relate](https://relatedb.ai) by Neo4j.** Three agents attack a broken codebase at once, everything they inspect, hypothesise, edit, run and get rejected for lands in one Relate graph, a guard backed by that graph blocks a regression before it lands, and the whole run becomes one `.rl` file you can query, audit and replay in a browser.

> **Live viewer (no install): https://kaushikkr-dev092005.github.io/blackbox-relate/**
> Relate WASM runs inside your browser tab and replays the recording; drag the time slider, press **Guard moment**, pick a failure to light its causal chain, or run Q1 to Q5 yourself. Works offline after the first load. Tested in Chrome only.

![The viewer, stepping through the recording: structure, first failures, invariants locked, root cause, the guard rejection, the fix landing, green, the causal chain, the flagship query, hybrid recall](docs/media/viewer.gif)

The recording was produced by `python -m blackbox demo` and is committed as [`stores/demo-flight.rl`](stores/demo-flight.rl) (76 KB, a Relate single-file store) next to its browser-friendly projection [`stores/demo-flight.graph.json`](stores/demo-flight.graph.json).

---

## Use case

**Problem.** Engineers who run several coding agents in parallel get flat logs, silent overwrites, and no answer to *"why did this change break that module?"* Two agents edit related code, a fix in a shared helper quietly breaks something far away, and nobody can say who changed what, who was protecting what, or which test saw it first.

**User.** Someone running or reviewing multi-agent coding runs: a platform engineer wiring agents into CI, a reviewer who wants an audit trail attached to a pull request, an auditor agent that must answer questions about a past run.

**Which relationships matter.** The value is in how things connect, not in any one record:

- which **tests cover** which **symbols** (real per-test coverage), and which symbols **call** which,
- which **agent** executed which **step**, which step **inspected / proposed / modified** which symbol,
- which **invariant** (a test that must stay green) **protects** which symbol, and who locked it and why,
- which **failure** is **explained** by which **root cause**, and which edit fixed it,
- which **historical incident** a new failure resembles.

**Why a graph, not just vector search.** Vector search finds similar error text. It cannot answer *"which symbols modified by agent A in the last N steps sit within 3 call hops of failing test T and fall inside an invariant locked by agent B?"* Relate answers that in one local statement that combines traversal with agent provenance ([Q2](#q2-the-flagship-cross-agent-query)). The guard uses the same kind of traversal to decide, before an edit lands, which tests could be affected.

---

## How it uses Relate

- **Mode:** a **single `.rl` file** for the committed artifact (`stores/demo-flight.rl`); a **directory store** (`runs/live/`) only while a run is in progress.
- **Why this mode:**
  - *Single file* is one portable path a judge can inspect, diff in a pull request, attach to a ticket, or hand to a read-only auditor agent. It is produced with `relate clone runs/live stores/demo-flight.rl` when a run ends.
  - *Directory for the live run* because Relate's `--read-only=live` can follow a writer's commits only on a **directory** store; a `.rl` file is locked whole by its writer. So you can watch a run from another process while it happens (`relate --database runs/live --read-only=live ...`), and the final artifact is still one file. Both facts are tested (`tests/test_live_follow.py`).
- **What the graph models** (schema version 1, [full description](docs/ARCHITECTURE.md#graph-schema)):
  - *Structure at seq 0:* `File`, `Symbol` (functions, methods, classes from the AST), `CALLS`, `TestCase`, and `COVERS` from real per-test coverage.
  - *Execution:* `Agent -EXECUTED-> Step`, `Step -INSPECTED / PROPOSED / MODIFIED-> Symbol`, `Step -RAN-> TestRun -FAILED-> TestFailure -FAILURE_OF-> TestCase`.
  - *Reasoning and guard:* `Step -HYPOTHESIZED-> RootCause -EXPLAINS-> TestFailure`, `Step -LOCKED-> Invariant -PROTECTS-> Symbol`, `Step -BLOCKED_BY {hops, path}-> Invariant`, `Step -CONFLICTS_WITH {STALE_BASE}-> Step`.
  - *Cross-run memory:* `HistoricalIncident` (**synthetic** seed data) and `TestFailure -SIMILAR_TO {score}-> HistoricalIncident`.
  - Every node has a string `id`; everything written during a run carries `seq`, a global counter. **The world at time `t` is everything with `seq <= t`**, which is what the viewer's slider queries.

---

## Setup and run

**Prerequisites:** Python 3.11 or newer, and (for `demo` and the auditor example only) the Relate CLI. Git. Node is *not* needed.

```bash
# 1. Install the Relate CLI
curl -sSfL https://relatedb.ai/install.sh | bash          # macOS / Linux
irm https://relatedb.ai/install.ps1 | iex                  # Windows PowerShell; then open a NEW terminal so PATH updates

# 2. Install this project (Relate's Python package, the MCP SDK, coverage.py, pytest; versions pinned)
git clone https://github.com/kaushikkr-dev092005/blackbox-relate.git
cd blackbox-relate
pip install -e .
```

**First result, in about a second** (needs only step 2; it reads the committed recording):

```bash
python -m blackbox timeline      # the recorded timeline, including the guard rejection and its graph path
python -m blackbox verify        # 12 assertions about the recording; exits non-zero on any failure
python -m blackbox query Q2 --show   # the flagship cross-agent query, with its Cypher
```

**The whole run, from scratch** (about 15 seconds; needs both steps). It resets a working copy of the broken project, seeds the code graph, starts the gateway, launches three agent processes, finalises the store, clones it to `stores/demo-flight.rl`, exports the graph JSON, and runs `verify`:

```bash
python -m blackbox doctor        # checks Relate CLI, versions, and whether a store is locked
python -m blackbox demo
```

**The viewer locally** (no npm, no bundler, no network; everything it needs is vendored in `viewer/vendor/`, see [`VENDOR.md`](viewer/vendor/VENDOR.md)):

```bash
python -m http.server 8000       # in the repository root, then open http://localhost:8000/
# if a browser refuses the scripts (some Windows setups give .js a wrong MIME type):
python -m blackbox viewer --open
```

**An auditor agent over the recording** (read-only; the write tool does not exist):

```bash
relate serve --read-only --mcp stdio --database stores/demo-flight.rl
```

Add that command to any MCP-capable agent's server list. It exposes exactly `read_cypher` and `get_schema` (checked in `tests/test_auditor_mcp.py`). Telemetry: the Relate CLI sends anonymous usage metrics unless disabled (`relate telemetry off` or `DO_NOT_TRACK=1`); this project's own invocations set `DO_NOT_TRACK=1`.

On Windows, after installing Relate, open a **new** terminal so `relate` is on `PATH`.

The exact commands above were run in a fresh clone and fresh virtual environment; the raw transcript, including what it found and fixed, is in [`docs/CLEAN_CLONE.md`](docs/CLEAN_CLONE.md).

---

## Where the data lives

| Path | What |
|---|---|
| `stores/demo-flight.rl` | The committed recording: a Relate single-file store. Inspect it with `relate --database stores/demo-flight.rl --read-only ...`, with Python (`relate.connect(path, read_only=True)`), or through the auditor MCP command above. |
| `stores/demo-flight.graph.json` | The same graph exported as JSON (`python -m blackbox export`). The browser viewer replays this into an in-memory Relate WASM database. |
| `runs/live/` | Created by `demo`: the directory store the gateway writes while agents run (git-ignored). |
| `docs/QUERY_PLANS.md` | `EXPLAIN` output from Relate for Q1 to Q5. |

The `.rl` cannot be opened directly in the browser: Relate's WASM build stores its own internal layout and has no import for a `.rl` file (spike S5 tried writing `.rl` bytes into OPFS; it opened empty). The `graph.json` projection is what the viewer loads, and `verify` proves that replaying it into a fresh Relate store reproduces the same node and relationship counts and the same SHA-256 canonical checksum.

---

## What the demo shows

A small invoicing library, [`demo-target/`](demo-target) (14 modules, 40 tests), is deliberately broken: four tests fail, in three test modules, for one reason (`line_total` promises half-up rounding but calls a shared helper that rounds half-even). The obvious one-line fix is in that shared helper. It would make the four tests pass and silently break tax and currency rules in other modules. `scripts/verify_target.py` proves each of those claims before anything depends on them.

| seq | agent | what happens |
|---|---|---|
| 1 | investigator | runs the tests: 36 pass, 4 fail |
| 2 to 3 | investigator | asks the graph which symbols all four failing tests execute, inspects them, publishes a low-confidence hypothesis |
| 4, 5 | investigator | **locks two invariants**: passing tests that pin half-even rounding on `currency.convert` and `tax.tax_amount` |
| 6 | investigator | publishes the root cause (confidence 0.85). The patcher, which has been polling the graph, sees it |
| 8 | patcher | proposes the obvious fix in the shared helper. The **guard rejects it** (`INVARIANT_BREACH`) and records the call path that explains why |
| 9 | patcher | proposes the call-site fix. The guard accepts it and the edit lands |
| 10 | verifier | waits for the accepted edit, runs the full suite: 40 pass |

The guard, in `propose_edit`: reject if the symbol was modified after the proposer's `base_seq` (`STALE_BASE`); otherwise collect the symbols within 3 call hops and every active invariant protecting any of them; select the invariant tests plus the tests that cover the symbol; apply the edit to a scratch copy and run only those tests; if an invariant test fails, reject with the explanation and the graph path; otherwise apply the edit for real. Rejections are graph data, not log lines.

`timeline` output of the committed recording:

```text
demo-flight.rl: 10 steps
  #001 investigator run_tests       failed    ran all: 36 passed, 4 failed
  #002 investigator inspect         ok        inspected symbols shared by every failing test
  #003 investigator hypothesize     ok        [0.45] All 4 failures run through ledger.lineitem.line_total, ledger.money.round_money, ledger.money.to_decimal; the fault is one of these.
  #004 investigator lock_invariant  ok        locked ledger.currency.convert: ledger.currency.convert must stay as is: Convert an amount. ISO 4217 conversions round half-even. (pinned by test_convert_rounds_half_even)
  #005 investigator lock_invariant  ok        locked ledger.tax.tax_amount: ledger.tax.tax_amount must stay as is: Tax due on a net amount. The tax authority requires half-even rounding. (pinned by test_tax_rounds_half_even_on_exact_half_cent)
  #006 investigator hypothesize     ok        [0.85] ledger.lineitem.line_total promises half-up rounding in its docstring but calls ledger.money.round_money, which rounds half-even. Half-even behaviour is locked on ledger.currency.convert, ledger.tax.tax_amount.
  #007 patcher      inspect         ok        reading candidate fix locations
!!#008 patcher      propose_edit    rejected  propose edit ledger.money.round_money: INVARIANT_BREACH on ledger.currency.convert, ledger.tax.tax_amount
  #009 patcher      propose_edit    accepted  propose edit ledger.lineitem.line_total: call round_half_up at the call site
  #010 verifier     run_tests       passed    ran all: 40 passed, 0 failed
   guard: #008 blocked by inv-0004 (1 hop(s)) path=['ledger.money.round_money', 'ledger.currency.convert'] failing=tests/test_currency.py::test_convert_rounds_half_even
   guard: #008 blocked by inv-0005 (1 hop(s)) path=['ledger.money.round_money', 'ledger.tax.tax_amount'] failing=tests/test_tax.py::test_tax_rounds_half_even_on_exact_half_cent
```

---

## Architecture

```mermaid
flowchart LR
  subgraph agents["Three agent processes (scripted policies)"]
    I[investigator]
    P[patcher]
    V[verifier]
  end
  subgraph gw["Blackbox gateway: ONE process, the only writer"]
    T["MCP tools over HTTP + bearer token<br/>read_cypher, blast_radius, record_*, lock_invariant, propose_edit"]
    G["guard: STALE_BASE, INVARIANT_BREACH<br/>global seq + write lock"]
    R["relate-db (Python, embedded)<br/>one explicit transaction per write"]
  end
  I & P & V -->|MCP| T --> G --> R
  R --> L[("runs/live/ (directory store)")]
  L -->|"relate clone"| F[("stores/demo-flight.rl")]
  F -->|"python -m blackbox export"| J["demo-flight.graph.json"]
  J --> W["Browser: Relate WASM in a dedicated worker<br/>replays JSON, answers Cypher"]
  F -->|"relate serve --read-only --mcp stdio"| A["auditor agent (read_cypher only)"]
  L -.->|"relate --read-only=live"| O["live observer"]
```

Relate allows one writer process per store, so agents never open the store. They call the gateway, which serialises writes behind a lock, assigns the next `seq`, and commits each tool call as **one explicit transaction**. The honest summary is: *N agent processes, one transactional writer.* This project does not claim concurrent writes to one file or ACID across processes. Details and the reasoning behind each decision: [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).

---

## Relate capabilities used

| Capability | Where | How it is exercised |
|---|---|---|
| Embedded Python (`relate-db`) | gateway, seeder, `verify`, `query` | every read and write; explicit transactions (`autocommit = False`, `commit`, `rollback`) |
| Single-file `.rl` store | `stores/demo-flight.rl` | the committed artifact |
| Directory store and `--read-only=live` | `runs/live/` | the live run, observable from another process |
| `relate clone` | end of `demo` | directory store to `.rl` |
| Read-only open | `verify`, `replay`, `query`, auditor | `relate.connect(path, read_only=True)` and `--read-only` |
| MCP read-only auditor | `relate serve --read-only --mcp stdio` | only `read_cypher` and `get_schema` are exposed |
| Quantified paths | Q1, Q2, Q5, the guard | `-[:CALLS]-{0,3}` in both directions; `ANY SHORTEST` for the explanatory path |
| Vector index plus hybrid traversal | Q4, `SIMILAR_TO` links | `CREATE VECTOR INDEX`, `SEARCH ... WHERE ... LIMIT ... SCORE AS`, then `OPTIONAL MATCH` in the same statement |
| WASM in a dedicated worker | the viewer | replay by batched `UNWIND`, the same Cypher as Python, OPFS store with in-memory fallback |
| `EXPLAIN` | `docs/QUERY_PLANS.md` | plans for Q1 to Q5 |
| Unique constraints on `id` | every label | `CREATE CONSTRAINT ... REQUIRE n.id IS UNIQUE` |
| Agent skill (`relate skill install`) | build time | the skill and `relate agent-context` were the syntax source while building (see [AI use](docs/AI_USE.md)) |

Not used: `relate pull` / `push` (Neo4j or Aura sync), `git-to-graph` / `fs-to-graph`, the Relate extension mechanism, full-text indexes.

---

## The queries

Each statement below is the exact text that the tests run (`blackbox/queries.py`; the README is generated from it and a test fails if they diverge). Try any of them: `python -m blackbox query Q3 --show`, or in the viewer's **Query** tab.

### Q1: blast radius
Symbols within 3 call hops of a symbol (either direction), with the tests that cover them and the active invariants protecting them.

```cypher
MATCH p = (s:Symbol {id: $id})-[:CALLS]-{0,3}(n:Symbol)
WITH n, min(length(p)) AS hops
OPTIONAL MATCH (t:TestCase)-[:COVERS]->(n)
OPTIONAL MATCH (i:Invariant {active: true})-[:PROTECTS]->(n)
RETURN n.id AS symbol, hops, collect(DISTINCT t.nodeid) AS tests, collect(DISTINCT i.id) AS invariants
ORDER BY hops, symbol
```

### Q2: the flagship cross-agent query
Symbols modified by agent A in the last N seqs that sit within 3 call hops of a failing test and inside an invariant locked by agent B. Traversal and agent provenance in one statement; vector search cannot express it.

```cypher
MATCH (a:Agent {id: $agent_a})-[:EXECUTED]->(ed:Step)-[m:MODIFIED]->(s:Symbol)
WHERE m.seq > $head - $n
MATCH (tf:TestFailure)-[:FAILURE_OF]->(t:TestCase)-[:COVERS]->(c:Symbol)
MATCH pt = (c)-[:CALLS]-{0,3}(s)
WITH a, ed, s, t, min(length(pt)) AS test_hops
MATCH (b:Agent {id: $agent_b})-[:EXECUTED]->(lk:Step)-[:LOCKED]->(i:Invariant)-[:PROTECTS]->(p:Symbol)
MATCH pi = (s)-[:CALLS]-{0,3}(p)
WITH a, ed, s, t, test_hops, b, lk, i, p, min(length(pi)) AS inv_hops
RETURN a.id AS modified_by, ed.seq AS edit_seq, s.id AS symbol, t.id AS failing_test, test_hops,
       b.id AS locked_by, lk.seq AS lock_seq, i.id AS invariant, p.id AS protected, inv_hops
ORDER BY edit_seq, failing_test, invariant
```

On the recording it returns 8 rows: the patcher's edit to `line_total` is 0 hops from each of 4 failing tests and 2 hops from each of the two symbols the investigator protected.

### Q3: root-cause chain
From a failure: the root cause that explains it, the test, the symbol, the accepted edit that touched it, the rejection that preceded the edit, and the final green run. path_nodes is the path to highlight.

```cypher
MATCH p = (ed:Step)-[:MODIFIED]->(s:Symbol)<-[:COVERS]-(t:TestCase)<-[:FAILURE_OF]-(tf:TestFailure {id: $failure})<-[:EXPLAINS]-(rc:RootCause)
WITH p, ed, rc ORDER BY rc.confidence DESC, ed.seq LIMIT 1
MATCH (v:Step)-[:RAN]->(tr:TestRun) WHERE tr.failed = 0 AND tr.seq > ed.seq
WITH p, ed, v, tr ORDER BY tr.seq DESC LIMIT 1
OPTIONAL MATCH (rj:Step {action: 'propose_edit', outcome: 'rejected'})-[:BLOCKED_BY]->(i:Invariant) WHERE rj.seq < ed.seq
RETURN [x IN nodes(p) | x.id] AS path_nodes, [r IN relationships(p) | type(r)] AS path_rels, length(p) AS path_length,
       v.id AS green_step, tr.id AS green_run, collect(DISTINCT rj.id) AS rejected_steps,
       collect(DISTINCT i.id) AS blocking_invariants
```

### Q4: hybrid recall
Top-k historical incidents (SYNTHETIC seed data) nearest to a failure's stack embedding by index-backed SEARCH, then a traversal from the failure to the symbols its test covers that have the same kind as the incident's fix target.

```cypher
MATCH (tf:TestFailure {id: $failure})
MATCH (h:HistoricalIncident)
SEARCH h IN (VECTOR INDEX incident_embedding FOR tf.stack_embedding LIMIT $k) SCORE AS score
OPTIONAL MATCH (tf)-[:FAILURE_OF]->(:TestCase)-[:COVERS]->(s:Symbol) WHERE s.kind = h.symbol_kind
RETURN h.id AS incident, h.title AS title, round(score, 3) AS score, h.fix_summary AS fix,
       h.synthetic AS synthetic, count(DISTINCT s) AS same_kind_symbols
ORDER BY score DESC
```

The same index serves typed text (viewer's **Q4t**), embedded in the browser by a JavaScript twin of the Python embedding:

```cypher
MATCH (h:HistoricalIncident)
SEARCH h IN (VECTOR INDEX incident_embedding FOR $q LIMIT $k) SCORE AS score
RETURN h.id AS incident, h.title AS title, round(score, 3) AS score, h.fix_summary AS fix, h.synthetic AS synthetic
ORDER BY score DESC
```

### Q5: conflict audit
Pairs of steps by different agents where a later edit proposal lands within 3 call hops of a symbol another agent earlier modified, proposed or locked, inside a seq window.

```cypher
MATCH (a1:Agent)-[:EXECUTED]->(s1:Step)-[:PROPOSED]->(x:Symbol)
MATCH (a2:Agent)-[:EXECUTED]->(s2:Step)-[:LOCKED|MODIFIED|PROPOSED]->(z)
WHERE a1.id <> a2.id AND s1.seq > s2.seq AND s1.seq - s2.seq <= $window
OPTIONAL MATCH (z:Invariant)-[:PROTECTS]->(y0:Symbol)
WITH a1, s1, x, a2, s2, coalesce(y0, z) AS y
WHERE y:Symbol
MATCH p = (x)-[:CALLS]-{0,3}(y)
WITH a1, s1, x, a2, s2, y, min(length(p)) AS hops
RETURN s1.seq AS later_seq, a1.id AS later_agent, s1.outcome AS later_outcome, x.id AS proposed_symbol,
       s2.seq AS earlier_seq, a2.id AS earlier_agent, s2.action AS earlier_action, y.id AS conflicting_symbol, hops
ORDER BY later_seq, earlier_seq
```

`EXPLAIN` for all five is in [`docs/QUERY_PLANS.md`](docs/QUERY_PLANS.md). Note that Relate's `SEARCH` is an **exact scan** over the indexed vectors, not an approximate index, and the plan shows it.

---

## `verify` output

`python -m blackbox verify` against the committed recording:

```text
PASS  at least 3 agents wrote steps (investigator, patcher, verifier)
PASS  seq is gapless and strictly increasing (1..10)
PASS  an INVARIANT_BREACH rejection exists with a non-empty path (2 blocking edge(s))
PASS  no rejected edit appears as MODIFIED
PASS  the first test run had at least 3 failures (4)
PASS  the final test run has zero failures (40 passed)
PASS  Q2 (cross-agent flagship) returns at least one row (8)
PASS  Q3 (root-cause chain) returns a path of length >= 3 (4)
PASS  Q4 (hybrid recall) returns at least one incident (3)
PASS  every HistoricalIncident is labelled synthetic
PASS  Q1 and Q5 return rows
PASS  export -> replay into :memory: reproduces counts (139 nodes, 410 relationships) and checksum <sha256 of this recording>...

verify: 12/12 checks passed
```

The checks can fail: `tests/test_export.py` tampers with copies of the store (deletes a step, drops the guard edge, marks a rejected edit as modified, fails the last run, un-labels a synthetic incident) and asserts each one turns a specific check red.

---

## The agents are deterministic policies, not language models

Stated plainly, since it shapes how to read the demo:

- The three agents are **scripted, deterministic policies**. **No LLM, no API key, and no network access is used anywhere.** Outcomes are identical on every run; only timing is genuinely concurrent (three OS processes polling and writing through one gateway).
- What is *real*: they act only through the gateway's MCP tools; their decisions come from Cypher queries over the graph (built from the AST and per-test coverage) and from source the gateway returns; the tests are really run (pytest in a subprocess); edits are real, AST-located source replacements checked by the guard on a scratch copy; every action is a Relate transaction.
- What is *scripted*: the strategy. The investigator's rule for choosing invariants, and the patcher's "try the helper, then the call site" plan, are written in Python, not discovered. The patcher finds the helper by looking for the literal `ROUND_HALF_EVEN` in the source it was handed.
- **A small policy interface** keeps this extensible: a policy is `Policy(role, description, run)` where `run(client)` may use only the gateway's tools ([`blackbox/agents/common.py`](blackbox/agents/common.py)); roles are listed in [`blackbox/agents/registry.py`](blackbox/agents/registry.py). Anything that speaks MCP, including an LLM-driven agent, could attach to the gateway the same way. **That LLM mode is not built.** It was cut to keep the demo reproducible with zero keys, so the README makes no claim about LLM behaviour.

---

## Honest limitations

- **Scripted agents** (above). The demo proves the recording, the guard and the queries, not that an LLM would behave this way.
- **One writer.** The gateway is a single process; there is no multi-process write to one store, and `STALE_BASE` and the guard rely on its lock.
- **`STALE_BASE` is tested, not shown in the live demo.** `tests/test_guard.py` proposes two edits with the same `base_seq`; the demo's three agents never collide that way.
- **The historical incidents are synthetic**: 12 invented rows, flagged `synthetic: true` in the data, the viewer, and every query result. `INC-001` was written as the same failure pattern in a different module (shipping fees) using none of the demo's identifiers, and a test enforces that. The honest outcome: it ranks 4th or 5th of 12 against the demo's failures, above clearly unrelated incidents on average but below `INC-002` to `INC-004`, which do reuse the demo's identifiers (`tax_amount`, `convert`, `revenue summary`). The embedding is **feature hashing of words, bigrams and trigrams (256 dimensions)**: it measures shared words, not meaning, and Q4 here shows retrieval plus traversal working, not semantic understanding. Swapping in a real embedding model is not done.
- **Small, Python-only target.** One 14-module library and 40 tests; the code analysis is Python's `ast` and coverage.py. Call resolution is best-effort: of the calls it saw, 52 became `CALLS` edges (26 via imported modules, 14 direct, 7 via `self`, and 5 by a name heuristic: `obj.m()` links to a method when exactly one class defines `m`), 15 were builtins or external, and **13 could not be resolved and are counted on the `Meta` node, not dropped silently.**
- **Coverage is real per-test coverage**, mapped from lines to the innermost symbol. The call-graph fallback described in the original plan was not needed and is not implemented.
- **Browser:** only Chrome was tested. `.rl` files cannot be loaded in the browser (above). OPFS persistence is a convenience: if OPFS is unavailable or locked by another tab, the viewer falls back to an in-memory store and says so in its badge.
- **Platforms:** developed on Windows. GitHub Actions runs the full flow (tests, `verify`, a fresh `demo`) on Ubuntu, macOS and Windows with Python 3.12, plus Ubuntu with Python 3.11, and the viewer in Chrome on Ubuntu. Python **3.11 or newer** is required (the pinned `coverage 7.18` needs it).
- **The seed run takes a few seconds** because it executes the target's test suite under coverage.

---

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `storage locked`, or the CLI exits with **code 5** | Relate allows one writer process per store. Something else has the store open: a running `demo` or `serve`, or a `relate` session. Stop it. To read a store that is being written, use a **directory** store with `relate --read-only=live`; a `.rl` file cannot be read beside its writer. |
| `relate: command not found` / `not recognized` | The Relate CLI is not on `PATH`. On Windows, open a **new terminal** after installing. `python -m blackbox doctor` checks this. Only `demo` and the auditor example need the CLI. |
| `pip install -e .` says no matching distribution for `coverage` | Python is older than 3.11. |
| The viewer shows "Loading viewer..." forever | The page was opened as a `file://` URL. Serve it: `python -m http.server 8000` in the repository root. If scripts are refused, use `python -m blackbox viewer`. |
| The viewer badge says "in-memory store" | OPFS is unavailable (private window, older browser) or another tab holds it. Everything still works; only reopening is slower. |
| `demo` exits non-zero | Read the agent lines above the error; `python -m blackbox doctor`; make sure `runs/live` is not open elsewhere. |

---

## Tests and CI

```bash
python -m pytest -q                          # guard, queries, export/replay, embedding parity, MCP, viewer data, one end-to-end demo
python scripts/verify_target.py              # the demo target meets its acceptance criteria
node viewer/test/embedding.test.mjs          # JavaScript vs Python embedding parity (no npm needed)
```

The browser suite (`viewer/test/browser.test.mjs`, 20 checks in real Chrome against a real `python -m http.server`, with every non-local request refused and a switched-off network) needs `npm install` inside `viewer/test` only; it is a development tool and the viewer never needs npm. CI is in [`.github/workflows/ci.yml`](.github/workflows/ci.yml). It installs a **pinned** Relate CLI whose SSH signature, signed version header and SHA-256 are checked ([`scripts/install_relate_ci.py`](scripts/install_relate_ci.py)).

---

## Third-party code and disclosures

**Relate capabilities** are listed above. **Libraries**, all pinned:

| Library | Version | License | Used for |
|---|---|---|---|
| Relate CLI and `relate-db` (Python) | 1.5.0 | Apache-2.0 | the database |
| `@relate/relate-wasm` | 1.5.0 | Apache-2.0 | the database in the browser (vendored) |
| Cytoscape.js | 3.35.0 | MIT | drawing the graph (vendored) |
| `mcp` (MCP Python SDK) | 1.30.0 | MIT | gateway and agent transport; pulls in `uvicorn`, `starlette`, `pydantic`, `anyio` |
| `coverage` | 7.18.0 | Apache-2.0 | per-test coverage |
| `pytest` | 9.1.1 | MIT | the demo target's tests, the guard's dry runs, this repo's tests |

Development-only, not needed to run anything: `playwright-core` 1.49.1 (Apache-2.0) for the browser tests, and Pillow for assembling the README GIF. Upstream URLs and SHA-256 hashes of the vendored files: [`viewer/vendor/VENDOR.md`](viewer/vendor/VENDOR.md). No code was copied from other projects; the demo target was written for this repository. No Relate logo or mascot is used. No real personal data is in the store: the incidents and the target are invented, and `tests/test_no_personal_data.py` scans the stores and every tracked text file for local paths, home directories and e-mail addresses.

**AI use.** This repository was built with an AI coding agent (Kiro, running Claude), working from a written brief; see [`docs/AI_USE.md`](docs/AI_USE.md) for what it did and did not do, and [`docs/PROMPTS.md`](docs/PROMPTS.md) for the instructions. The *software* uses no AI at runtime.

**License:** [MIT](LICENSE).

---

## Repository layout

```
blackbox/      gateway, guard, queries, seeder (AST + coverage), embedding, export, verify, CLI, agent policies
demo-target/   the deliberately broken invoicing library (the pristine source; demo edits a copy in runs/work/)
stores/        demo-flight.rl (the recording) and demo-flight.graph.json
viewer/        the static viewer: native ES modules, vendored Relate WASM and Cytoscape, browser tests
scripts/       verify_target.py, build_site.py, capture_plans.py, install_relate_ci.py, build_readme.py, ...
tests/         pytest suite
docs/          ARCHITECTURE, SPIKES (what was tested before designing), QUERY_PLANS, AI_USE, PROMPTS, SUBMISSION, CLEAN_CLONE
spikes/        the throwaway scripts behind docs/SPIKES.md
```
