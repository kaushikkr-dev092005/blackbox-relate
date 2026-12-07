# Prompts and instructions used

This file records the instructions given to the AI coding agent (Kiro, running Claude) that built this repository, in order. Instructions from the author are quoted verbatim; the long master brief is summarised (its full text is long, and was given as a single message). See also [`AI_USE.md`](AI_USE.md).

## 0. Master build prompt (summary)

The first message was one long brief titled "BUILD PROMPT: Blackbox.relate": *a flight recorder and causal time-machine for multi-agent coding runs, built on Relate by Neo4j*, for the Relate by Neo4j Hackathon on Devpost (theme "Context, connected"). It specified:

- **Constraints and judging:** the scoring table (Relate and connected context 30, functionality 25, usefulness 20, documentation and reproducibility 15, creativity 10); the rules that disqualify (start on or after 11 Nov 2026, public repo with the `relate` topic, a persistent Relate store committed, a demo video of at most 2 minutes, setup instructions, disclosure of Relate capabilities and AI tools, no keys committed, no Relate logo changes, an Apache-2.0 or MIT licence, no personal data); it must work on Windows, macOS and Linux without bash.
- **Verified facts about Relate** to design against, and **spikes S1 to S6 to run first**: install, Python embedding, vector, paths, browser WASM, modes and tooling, with the instruction to record every outcome in `docs/SPIKES.md` and not to start milestone M1 before S1 to S5 were done.
- **The product:** three agents attack a broken codebase concurrently; everything they do goes into one Relate graph through a single-writer gateway; a graph-backed guard (`STALE_BASE`, `INVARIANT_BREACH`) stops a regression before it lands; the result is a portable `.rl` file with a browser time-machine viewer. The demo story, graph schema, gateway contract, demo target, scripted agents, queries Q1 to Q5, viewer features, repository layout, commands, `verify` assertions, milestones M0 to M6 with a cut order, and the README, submission and video requirements.
- **Rules for working:** no faking; no overclaiming; verify every snippet and flag against the real tool; pin dependencies; report and stop when a definition of done is not met; small commits; keep this file updated.

## Log of later instructions

1. > Start with S1 now. When S1 to S6 are done, post a short summary of the decisions and then begin M1.

   Spikes S1 to S6 were run; outcomes are in [`SPIKES.md`](SPIKES.md). The agent stopped before M1 to ask for permission to create the public repository.

2. > YES CREATE THE REPO

   Public repository `blackbox-relate` created with topics `relate` and `relate-neo4j-hackathon`.

3. > YES PROCEED AHEAD WITH M1  /  CONTINUE

   M1: the hand-written demo target (`demo-target/`, 40 tests, 4 failing), `scripts/verify_target.py`, the AST and per-test-coverage seeder.

4. > yes proceed ahead

   M2: the gateway (single writer, global `seq`, explicit transactions), the guard, MCP over HTTP with a bearer token, three scripted agent processes, `demo`, `serve`, `replay`.

5. > yes proceed

   M3: synthetic historical incidents, queries Q1 to Q5, export and replay with a checksum, `verify`, the deterministic embedding with a JavaScript twin and shared parity vectors, `EXPLAIN` plans.

6. M4 approval, verbatim:

   > Approved. Proceed with both choices:
   >
   > **1. No bundler:** Use native ES modules throughout the viewer. No Vite, webpack, CDN or runtime npm dependency. Judges should be able to launch the static viewer using `python -m http.server`.
   >
   > **2. Vendor dependencies:** Commit the Relate WASM package and Cytoscape ESM distribution into `viewer/vendor/`. The approximately 7.5 MB repository increase is absolutely acceptable for offline reliability and reproducibility.
   >
   > Please observe these implementation requirements:
   >
   > - Vendor all required Relate assets: `relate.js`, `relate_bg.wasm`, `trap.js` and the complete `snippets/` directory.
   > - Use a dedicated module worker for Relate, especially for OPFS.
   > - Use Cytoscape's native ESM distribution.
   > - Pin dependency versions and document upstream URLs, licenses and SHA-256 hashes in `VENDOR.md`.
   > - Verify WASM MIME handling and all worker/module imports through the actual static server.
   > - Ensure the viewer works without network access after the initial page load.
   > - Add an in-memory fallback if OPFS is unavailable.
   > - Do not compromise the native Relate incident artifact / browser-compatible graph projection architecture.
   >
   > **Acceptance test:** A fresh Git clone followed by `python -m http.server 8000` must launch the viewer successfully without npm install, a bundler, a CDN or external dependency downloads.
   >
   > Prioritize reliability and a complete offline judge experience over minimizing repository size.

   M4: the static viewer. The acceptance test was run against a fresh clone from GitHub.

7. M5 decisions, verbatim:

   > Proceed with M5 using these decisions:
   > 1. Enable Pages: Yes — enable GitHub Pages via `gh api`, verify the live URL serves the Relate WASM viewer cleanly with `demo-flight.relate`, and add the live URL to `README.md`.
   > 2. --llm mode: Skip it. Keep the agents deterministic so the demo is 100% reproducible with zero API keys, and state honestly in `README.md` that the agents use deterministic policies (structured behind an extensible policy interface) while executing real AST queries, file patches, test runs, and concurrent Relate ACID transactions.
   > 3. INC-001: Yes — reword `INC-001` (keep it clearly labeled `synthetic`) so it represents the same failure pattern in a different module/function with distinct error phrasing rather than sharing exact identifiers with the demo bug, proving genuine semantic vector similarity + Cypher traversal.

   How the agent applied them, where it departed from the wording, and why:
   - The recording is `demo-flight.rl`; `.relate` is not a Relate store extension (spike S1), so the live viewer was verified against `demo-flight.graph.json`, the projection of that `.rl`.
   - The README says the agents use deterministic policies behind a small policy interface (`Policy`, which the agent added because none existed), and that tests, source patches and Relate transactions are real. It does **not** say "concurrent ACID transactions": each tool call is one explicit transaction in a single writer process, and the project's brief forbids claiming ACID across processes.
   - `INC-001` was reworded as requested and a test enforces that it shares no identifier with the demo target. Measured result, reported in the README: it ranks 4th or 5th of 12, so the data does not demonstrate "genuine semantic" similarity; the embedding is lexical.

## Second mission: the causal event graph

A second long message set the goal and the rules (summarised; the message is long):

> In four days, turn this into a winning hackathon submission: (a) implement the features below on REAL recorded data, with the graph doing the work; (b) rebuild the documentation so a judge can understand, run, and be impressed within three minutes.

It gave the rubric (Creativity 10, Relate and connected context 30, Functionality and completeness 25, Usefulness 20, Documentation and reproducibility 15), the mandatory items, and these rules: *audit first* (`docs/AUDIT.md`, one page), *verify Relate, never assume* (`docs/RELATE_NOTES.md`), *the graph does the work*, *real data only*, *deterministic and offline by default*, *small committed steps wired into a verify script*, and a cut order (the optional MCP tool pack first, then browser WASM falls back to a labelled JSON snapshot, then extras; never cut the real recorded run, blame, the stale-read detector, fork/replay/diff or the README). Six phases: audit; an Event graph (`Event`, `File`, `FileVersion`, `Test`, `HAS_EVENT`, `NEXT`, `PERFORMED`, `DERIVED_FROM`, `READ`, `WROTE`, `SUPERSEDES`, `TRIGGERED`) with `docs/SCHEMA.md` and `docs/CAUSALITY.md`; blame and hazards; fork, intervene, taint, incremental replay and diff; waste, a hash chain and a static viewer; an optional MCP pack; and the README and docs rewrite with a reproducibility gate. "Do not start Phase N+1 until Phase N's acceptance checks pass", and "after each phase run verify, commit, print a 5-line status".

How the agent applied it, where it departed from the wording, and why:

- No LLM keys exist here, so the run is **scripted agents executing real file operations and real `pytest`**; the README and `docs/CAUSALITY.md` say so on the first screen, and tokens and cost are not recorded (never invented).
- The old `replay` command became `timeline`; `replay` now means fork re-execution.
- The optional MCP tool pack (Phase 5) was cut first, as the cut order allowed.

### The redesign of the guard viewer (live steering message)

The author sent a screenshot of a workflow-studio interface and a saved HTML design export, with this instruction (abridged):

> Redesign the UI/UX of the Blackbox.relate Isometric Workflow Viewer to match a clean, ultra-tactile, sunlit SaaS BPM Studio aesthetic ... CRITICAL CONSTRAINT: Preserve 100% of the live Relate WASM 1.5.0 + durable OPFS engine, Cypher `seq <= t` graph slicing, `Open graph.json` loader, Q1-Q5 interactive Cypher query execution, causal chain computation, and keyboard shortcuts. Only upgrade the visual design system, layout architecture, isometric SVG rendering, and interactive micro-animations.

The agent kept every engine path and test hook (the 20 original browser checks pass unchanged), built the isometric renderer from the recording's own data, and reported where real data differs from the brief (two invariants block step 8, not one; the store is a durable OPFS store, not "single-file"; the tooltip says "0 external network calls", not "0 network calls", because the recording is fetched from the same origin).

### Later messages, verbatim

> push all the changes to github

> it still showing the old design

(The page was a stale browser cache: GitHub Pages sends `max-age=600`. The fix stamps every asset URL with a content hash.)

> add the latest workflow design to the readme remove the older one as all its features can be clearly seen here make sure project is ready to ship end to end for the hackathon

The README now shows the new design, the old GIF of the previous design was replaced, and the remaining shipping work is listed in [`SUBMISSION.md`](SUBMISSION.md).
