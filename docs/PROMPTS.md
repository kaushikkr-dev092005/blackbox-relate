# Prompts and instructions used

This file records the instructions given to the AI coding agent that built this repository, in order.

## 0. Master build prompt (summary)
The builder received one long brief, "BUILD PROMPT: Blackbox.relate": a flight recorder and causal time-machine for multi-agent coding runs, built on Relate by Neo4j. Key instructions:
- Run spikes S1 to S6 first (install, Python embedding, vector, paths, browser WASM, modes) and record outcomes in `docs/SPIKES.md` before building.
- Milestones M0 to M6, commit at the end of each, keep this file updated.
- One writer process (a gateway) serving three scripted agent processes over MCP, with a graph-backed guard (`STALE_BASE`, `INVARIANT_BREACH`).
- A deterministic zero-key embedding implemented identically in Python and JavaScript.
- Queries Q1 to Q5, a `verify` command, and a static WASM viewer with a time-machine slider.
- Rules: no faking, no overclaiming, verify every snippet against real Relate, disclose all AI and third-party tools.

(The full brief is the author's private working document; it is summarised here rather than copied verbatim.)

## Log
- 2026-12-07: "Start with S1 now. When S1 to S6 are done, post a short summary of the decisions and then begin M1." Spikes S1 to S6 executed; see `docs/SPIKES.md`.
- 2026-12-07: "YES CREATE THE REPO" then "YES PROCEED AHEAD WITH M1" (confirmations: public repo lackbox-relate with topics 
elate and 
elate-neo4j-hackathon; proceed with M1). M1 built: hand-written demo target (demo-target/, 40 tests, 4 failing), scripts/verify_target.py, AST + per-test-coverage seeder.
- 2026-12-07: "yes proceed ahead" (go-ahead for M2). M2 built: gateway (single writer, global seq, explicit transactions, STALE_BASE and INVARIANT_BREACH guard), MCP HTTP server with bearer token, three scripted agent processes, demo, serve, 
eplay, guard/MCP/concurrency tests.
- 2026-12-07: "yes proceed" (go-ahead for M3). M3 built: 12 synthetic historical incidents + SIMILAR_TO linking, query presets Q1-Q5 (Q4 also over typed text), export/replay to graph.json with checksum, verify (12 checks), deterministic embedding with a JavaScript twin and shared parity vectors, EXPLAIN plans in docs/QUERY_PLANS.md.
- 2026-12-07: M4 approved with constraints: no bundler/CDN/runtime npm, vendored Relate WASM (`relate.js`, `relate_bg.wasm`, `trap.js`, `snippets/`) and Cytoscape ESM in `viewer/vendor/` with pinned versions, URLs, licenses and SHA-256 in `VENDOR.md`; dedicated module worker with OPFS and an in-memory fallback; verify WASM MIME and worker/module imports through the real static server; offline after load; acceptance test = fresh git clone + `python -m http.server 8000` with no npm, bundler, CDN or downloads; keep the native `.rl` artifact and the graph.json projection architecture intact.
