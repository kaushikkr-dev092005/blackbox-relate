# Devpost submission: ready to paste

Fields are in the order Devpost asks for them. Anything marked **TODO** cannot be done from the repository and needs the author.

## Title
Blackbox.relate

## Tagline (short description)
A flight recorder and causal time machine for multi-agent coding runs: a graph-backed guard rejects a harmful edit before it lands (scripted demo), and a causal event graph explains the run afterwards (blame, stale reads, waste, counterfactual replay), all as Cypher over a Relate store you can open in your browser.

## Links
- Source code (public, topics `relate` and `relate-neo4j-hackathon`): https://github.com/kaushikkr-dev092005/blackbox-relate
- **Judge entry point** (Which Agent Erased the Fix?, no sign-in): https://kaushikkr-dev092005.github.io/blackbox-relate/viewer/incident.html
- Live guard demo (Relate WASM in the browser, no install): https://kaushikkr-dev092005.github.io/blackbox-relate/
- Live causal event graph (opens the committed Relate store itself): https://kaushikkr-dev092005.github.io/blackbox-relate/trace.html
- Demo video: the owner's own video is attached to the submission (none is generated or stored in this repository). A narration and shot list is in `docs/DEMO_SCRIPT.md`; no recording has been made from it (video pending).
- Committed Relate stores: `stores/trace.rl` (act 2, 11 runs) and `stores/demo-flight.rl` (act 1), single-file stores.

## Inspiration / the problem
People who run several coding agents in parallel get flat logs and silent overwrites. Two questions have no good answer: *"will this edit break something far away?"* before it lands, and *"who broke the build, what depended on it, what was wasted, and what if the agent had not made that mistake?"* afterwards.

## What it does
**Act 1, prevent (scripted agents).** Three agents fix a deliberately broken invoicing library. A guard backed by the Relate graph computes the blast radius of a proposed edit, runs only the affected tests on a scratch copy, and rejects the obvious but harmful fix with the call path that explains why. **Act 2, explain.** A recorded multi-agent run becomes an event graph with `DERIVED_FROM` causal edges. On it: blame (ranked root-cause candidates with evidence), hazard detectors (stale read, clobbered write, doom loop, invented API), fork and *incremental* replay that re-executes only the affected 12% to 55% of events and diffs the result, a waste score from recorded fields, and a SHA-256 hash chain with pinned heads. Two static viewers answer every view with Cypher in the browser; "Ask the graph" shows the exact statement beside each result.

## Real-agent evidence, kept small and scoped
One four-session trial with Claude Code on a six-test project (separate from the 42-test incident replay): with the guard off, agent B erased agent A's change while all six landed-workspace tests passed; with enforcement on, Blackbox held B's claim, A's change survived, B's task remained unfinished, and all six tests passed. The independent proposals conflicted before the named test ran and B supplied no on-arm patch, so regression prevention is unproven; unnecessary edit holds are N/A (zero edit holds). Reproduce offline with `python -m blackbox milestone all`; details in `docs/MILESTONE.md`.

## What connects to what (why a graph)
`Event -DERIVED_FROM {rule}-> Event` is the causal edge; `Event -READ / WROTE-> FileVersion -SUPERSEDES-> FileVersion` makes "this agent read a version that was already replaced" a pure graph question; `TestCase -COVERS-> Symbol -CALLS-> Symbol` and `Invariant -PROTECTS-> Symbol` drive the guard. Vector search cannot compute a transitive closure of dependence or a path with agent provenance; Relate does it in one statement.

## How we built it
- **One engine records and replays.** Scripted agents execute real file operations and real `pytest`; replay re-runs only tainted events, and an untainted event whose inputs changed raises `ReplayLeak` (a missing edge), so replay doubles as a completeness test of the graph.
- Everything analytic is Cypher: cones with `SHORTEST 1` (an unbounded `*` did not finish: 11,387 paths within 14 hops), hazard detectors, taint, diff and waste. The text shown in the browser is imported from the Python modules the tests run.
- The guard demo uses a single-writer gateway (Relate allows one writer per store) that three agent processes call over MCP.
- The browser opens the committed store by writing Relate's JSON snapshot into the slots of an OPFS store (found by decoding the catalog) and calling `RelateDb.open`; a labelled JSON replay is the fallback.
- Reproducibility gate `scripts/verify_all.py`: fresh clone, venv, install, guard demo, tests, hash chains and pins; CI on Linux, macOS and Windows plus two browser suites in real Chrome.

## Relate capabilities used
Embedded Python (`relate-db`) with explicit transactions; single-file `.rl` stores; directory store with `--read-only=live`; `relate clone` (including `--to-snapshot-format json`); read-only opens; `SHORTEST`, quantified path patterns and `EXISTS` subqueries; `CREATE VECTOR INDEX` with `SEARCH` plus a traversal in one statement; unique constraints; `EXPLAIN`; MCP read-only serving (`relate serve --read-only --mcp stdio`); Bolt serving verified with the `neo4j` Python driver; Relate WASM in a dedicated worker, native store loaded via OPFS, in-memory fallback. **Not used or not tried:** `relate pull` / `push`, the Neo4j Browser UI, `git-to-graph` / `fs-to-graph`, extensions, full-text indexes.

## Third-party tools and libraries
Relate CLI and `relate-db` 1.5.0 (Apache-2.0); `@relate/relate-wasm` 1.5.0 (Apache-2.0, vendored); Cytoscape.js 3.35.0 (MIT, vendored); Inter and JetBrains Mono (SIL OFL, vendored); `mcp` 1.30.0 (MIT); `coverage` 7.18.0; `pytest` 9.1.1. Development only: `playwright-core` 1.49.1, Pillow. Hashes and upstream URLs: `viewer/vendor/VENDOR.md`. No code was copied from other projects.

## AI tools used
Built by an AI coding agent, **Kiro running Claude**, from written briefs and the author's approvals (`docs/AI_USE.md`, `docs/PROMPTS.md`). The product uses no AI at runtime: no model calls, no API key.

## API keys and cost
**None needed.** No LLM or paid service is used.

## How to try it
- No install: open the two live links above. In the guard demo press **G** (Guard Moment); in the causal graph open **Ask**, pick **Who broke the build?** and press **Run Cypher in this tab**.
- Python 3.11+: `pip install -e .`, then `python -m blackbox verify --store stores/trace.rl --pin stores/trace.pins.json` and `python -m blackbox blame planted`.
- Everything from a fresh clone: `python scripts/verify_all.py` (needs the Relate CLI for the guard demo).

## Honest limitations (also in the README)
The agents in the recorded incident, the guard demo and the replay are scripted deterministic policies, not language models (the only real-model evidence is the small trial above: one tool, one model, six tests, no prevention shown); causality is inferred from recorded data flow, not proven (the `consumes` and `dataflow` edges are declared by each scripted step); blame returns ranked candidates, not a verdict; tokens and cost are not recorded; `replay --executor live` is deliberately unimplemented; the hash chain is tamper-evident, not tamper-proof (a consistent rewrite is only caught by the pinned heads); one writer process; the 12 historical incidents are synthetic and the embedding is lexical; small Python-only target; only Chrome was tested; `relate pull` / `push` and the Neo4j Browser UI were not tried; the optional MCP tool pack was cut.

A developer can also import an ordered JSON log from another tool and ask whether an edit used an outdated read. The server configuration example records two edits to one file. The graph compares the observed version, declared base and version replaced. Missing provenance produces **insufficient evidence**.

## Challenges
An unbounded path pattern exploded, so cones use shortest-path reachability. Declared data flow made the first stale-read rule false-positive on the control run, so it was tightened to same-file, same-agent. A raw `.rl` cannot be loaded in a browser, so the store travels as Relate's own snapshot and is verified by counts after loading. GitHub Pages caches every asset for ten minutes and showed a half-updated site, so asset URLs are now stamped with a content hash.

## What's next
An LLM-driven policy on the same gateway (real context-window edges instead of declared ones); a real embedding model for incident recall; the MCP tool pack (`who_touched`, `have_we_tried`, `claim_file`); more languages for the structure extraction.

## Built with
Python, Relate (embedded, CLI and WASM), MCP, coverage.py, pytest, Cytoscape.js, JavaScript (native modules), GitHub Actions and Pages.

## Before submitting (author checklist)
1. Upload the captioned MP4 and check that its Devpost link plays in a signed-out browser.
2. Confirm the repository is public and has the topics `relate` and `relate-neo4j-hackathon` (it does at the time of writing).
3. Open both live links in a private window, hard-refresh once, and press **G** / **Run Cypher in this tab**.
4. Paste this file's sections into the Devpost form.
