# Devpost submission: ready to paste

Fields are in the order Devpost asks for them. Items marked **TODO (M6)** cannot be filled in until the video exists.

## Title
Blackbox.relate

## Tagline (short description)
A flight recorder and causal time-machine for multi-agent coding runs: every inspection, hypothesis, edit, test run and guard rejection is one Relate graph, and the whole run is a single `.rl` file you can query, audit and replay in a browser.

## Links
- Source code (public, topics `relate` and `relate-neo4j-hackathon`): https://github.com/kaushikkr-dev092005/blackbox-relate
- Live viewer (Relate WASM in the browser, no install): https://kaushikkr-dev092005.github.io/blackbox-relate/
- Demo video (at most 2 minutes, viewable without login): **TODO (M6)**
- Committed Relate store: `stores/demo-flight.rl` (single file), with `stores/demo-flight.graph.json`, its browser projection.

## Inspiration / the problem
People who run several coding agents in parallel get flat logs, silent overwrites, and no answer to "why did this change break that module?" A fix in a shared helper can quietly break a rule in another module, and nobody can say who changed what, who was protecting what, or which test saw it first.

## What it does
Three agents attack a deliberately broken invoicing library at the same time. Everything they inspect, hypothesise, edit, run and get rejected for is written into one Relate graph. A **guard backed by that graph** computes the blast radius of a proposed edit, picks the tests covering the symbols near any locked invariant, runs them on a scratch copy, and rejects the edit if a locked test fails, recording the call path that explains why. The patcher then takes the right fix at the call site, the guard accepts it, and the verifier goes green. A second guard, `STALE_BASE`, rejects an edit made against an out-of-date view. The run ends as one `.rl` file and a static viewer with a time-machine slider.

## What connects to what (why a graph)
`TestCase -COVERS-> Symbol -CALLS-> Symbol`, `Agent -EXECUTED-> Step -PROPOSED / MODIFIED / INSPECTED-> Symbol`, `Invariant -PROTECTS-> Symbol`, `Step -BLOCKED_BY {hops, path}-> Invariant`, `RootCause -EXPLAINS-> TestFailure`, `TestFailure -SIMILAR_TO-> HistoricalIncident` (synthetic). Vector search finds similar error text; it cannot answer *"which symbols modified by agent A in the last N steps sit within 3 call hops of failing test T and fall inside an invariant locked by agent B?"* Relate answers that in one local statement (Q2), and the guard uses the same traversal before an edit lands.

## How we built it
- A single-writer **gateway** embeds Relate (Python). Agents are separate OS processes that call it over MCP (streamable HTTP, bearer token). Each write is one explicit transaction with a global `seq`.
- The code graph comes from Python's `ast` and **real per-test coverage** (coverage.py contexts).
- The live run uses a directory store (so `relate --read-only=live` can follow it); `relate clone` turns it into the committed `.rl`.
- The viewer is native ES modules with **Relate WASM in a dedicated worker** replaying the graph JSON, and Cytoscape for drawing. Every view is a Cypher query in the browser. No bundler, no CDN, no npm.
- `python -m blackbox verify` asserts 12 facts about the recording, including that export then replay into `:memory:` reproduces the graph's counts and SHA-256 checksum.

## Relate capabilities used
Embedded Python (`relate-db`) with explicit transactions; single-file `.rl` store; directory store with `--read-only=live`; `relate clone`; read-only opens; MCP read-only auditor (`relate serve --read-only --mcp stdio`); quantified path patterns and `ANY SHORTEST`; `CREATE VECTOR INDEX` with `SEARCH ... WHERE ... LIMIT ... SCORE AS` plus a traversal in the same statement; unique constraints; `EXPLAIN` (plans in `docs/QUERY_PLANS.md`); Relate WASM in a dedicated worker with an OPFS store and in-memory fallback; the Relate agent skill and `relate agent-context` as the syntax reference during the build. Not used: `pull`/`push`, `git-to-graph`/`fs-to-graph`, extensions, full-text indexes.

## Third-party tools and libraries
Relate CLI and `relate-db` 1.5.0 (Apache-2.0); `@relate/relate-wasm` 1.5.0 (Apache-2.0, vendored); Cytoscape.js 3.35.0 (MIT, vendored); `mcp` 1.30.0 (MIT) with uvicorn, starlette, pydantic and anyio; `coverage` 7.18.0 (Apache-2.0); `pytest` 9.1.1 (MIT). Development only: `playwright-core` 1.49.1 (Apache-2.0), Pillow. Hashes and upstream URLs of vendored files: `viewer/vendor/VENDOR.md`. No code was copied from other projects.

## AI tools used
The repository was built by an AI coding agent, **Kiro running Claude**, from a written brief and short human approvals (`docs/AI_USE.md`, `docs/PROMPTS.md`). The product itself uses no AI at runtime: no model calls, no API key.

## API keys and cost
**None needed.** No LLM or paid service is used, so there is no provider, model or key to configure.

## How to try it
- No install: open the live viewer; press **Guard moment**, pick a failure under **Causal chain**, or run Q2 under **Query**.
- Python 3.11+: `pip install -e .`, then `python -m blackbox timeline` and `python -m blackbox verify` read the committed recording in about a second.
- Whole run from scratch (also needs the Relate CLI): `python -m blackbox demo` (about 15 seconds).
- Viewer locally: `python -m http.server 8000` in the repository root.
Full steps, troubleshooting and the exit-code-5 explanation are in the README.

## Honest limitations (also in the README)
Agents are scripted deterministic policies, not language models; one gateway process is the only writer; `STALE_BASE` is tested but not in the live demo; the 12 historical incidents are synthetic, and the hashing embedding is lexical (the reworded `INC-001`, which shares no identifiers with the demo, ranks 4th or 5th of 12, so the data does not demonstrate semantic similarity); small, Python-only target with best-effort call resolution (13 calls unresolved and counted); only Chrome was tested in the browser, and a raw `.rl` cannot be opened there (the viewer replays the JSON projection).

## Challenges
Relate allows one writer per store, so the coordination design had to be a single gateway. A raw `.rl` cannot be loaded in the browser, so the graph travels as JSON and is proven equal by checksum. Hop counts in a path that continues into an invariant include that extra hop, which the guard's query had to account for.

## What's next
An LLM-driven policy attached to the same gateway; a real embedding model for the incident memory; more languages for the structure extraction; a pull-request comment generated from a recording; packaging the seeder as a Relate extension.

## Built with
Python, Relate (embedded, CLI and WASM), MCP, coverage.py, pytest, Cytoscape.js, JavaScript (native modules), GitHub Actions and Pages.
