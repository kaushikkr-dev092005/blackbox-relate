# Demo video script (90 seconds)

The video is **not in the repository**; it has to be recorded and attached to the Devpost entry. This is the storyboard to follow. Every moment below is a real state of the real viewers, and every number on screen is the number the tests pin.

**Set-up before recording** (two minutes, once)

1. `python -m http.server 8000` in the repository root, or use the live site: https://kaushikkr-dev092005.github.io/blackbox-relate/ (hard-refresh once with Ctrl+Shift+R).
2. Chrome, window 1440 x 900 or larger, browser zoom 100%, a clean profile (no extensions drawing over the page), notifications off.
3. Open two tabs: `viewer/` (guard demo) and `viewer/trace.html` (causal graph). Start the guard tab at `#t=1`.
4. A terminal in the repository root with a large font, for the last ten seconds.
5. Record the screen at 1080p, voice-over on a separate pass if easier; keep the cursor slow and let each animation finish.

| Time | On screen | What to do | Voice-over |
|---|---|---|---|
| 0:00 to 0:06 | Guard viewer at `#t=10`, the whole isometric path visible | nothing, hold | "Coding agents now work in parallel, and when something breaks, the log is flat. Blackbox.relate turns a run into one Relate graph." |
| 0:06 to 0:16 | Same tab, press **Play** from t=1 (or scrub with the right arrow) | let slabs drop in one by one, stop at t=7 | "Three agents fix a broken invoicing library. The investigator runs the tests, four fail, and it locks two invariants so a tempting fix cannot break tax and currency rules." |
| 0:16 to 0:30 | Press **G** (Guard Moment) | the crimson packet reaches the black gate, the prism shockwave rings, step 8 recoils, the inspector card lands on `#8 propose_edit REJECTED` with the red diff | "The patcher proposes the obvious fix. The guard walks the call graph, runs only the affected tests on a scratch copy, and rejects it, with the path that explains why." |
| 0:30 to 0:38 | Press the right arrow twice (t=9, t=10) | the emerald pulse runs to `#9` and `#10`; the dock badge flips from `36/40 pass` to `40/40 pass` | "The call-site fix is accepted. Green." |
| 0:38 to 0:48 | Inspector, **Query** tab, press **Q2**, then **Run Cypher in this tab** | the table fills: 8 rows, a millisecond timing under it | "Every view is a Cypher query. This one runs in the browser, in Relate WASM: symbols one agent modified, within three call hops of a failing test, inside another agent's invariant." |
| 0:48 to 0:54 | Click the bottom-left rail link to the causal graph | `trace.html` opens; the badge reads "native store opened in Relate WASM (OPFS)" | "Act two: explain a run after the fact. This is the committed Relate store, opened as is in the browser." |
| 0:54 to 1:06 | Press **Ask**, choose **Who broke the build?**, **Run Cypher** | the exact Cypher is visible above the rows; the top row is `138 ada ledger/lineitem.py`; the graph highlights it | "Who broke the build? The graph ranks the writes behind the failing run. Ada's write at event 138 overwrote Ben's work from a stale read." |
| 1:06 to 1:16 | Rail **Hazards**, click event 57, then **Trace the causal cone** on 138 | red stale-read and clobber edges; the cone shows 45 events it depended on and 12 it influenced | "Hazards are Cypher too: a stale read, a six-call doom loop, an API nobody wrote. And every event has a causal cone." |
| 1:16 to 1:26 | Rail **Fork split view** (`fix-race-replay`) | recording above, replay below, diff colours; the explorer says "re-executed 18 of 150 (12.0%), reused 132, inserted 3"; the diff tab lists one test flipping to pass | "What if ada had not written from that stale read? Fork the run, replay only the 18 affected events, reuse the other 132, and diff." |
| 1:26 to 1:30 | Terminal: `python -m blackbox verify --store stores/trace.rl --pin stores/trace.pins.json` | `verify: 8/8 runs intact`, `pinned head hashes ...: all match` | "Hash-chained and pinned: tamper-evident. The agents are scripted and causality is inferred, and the README says so. Blackbox.relate." |

**Do not claim in the voice-over:** that the agents are language models (they are scripted), that causality is proven (it is inferred from recorded data flow), that tokens or dollars were measured (they were not recorded), or that the hash chain is tamper-proof (it is tamper-evident; a consistent rewrite is only caught by the pin).

**If a take goes wrong:** the states are deterministic. `#t=7`, `#t=8` and so on restore any moment; `trace.html#mode=compare&run=fix-race-replay` and `trace.html#mode=hazards&sel=57` restore the act 2 shots.

**Checklist before uploading:** the video is 2 minutes or less, viewable without logging in, shows the project running, and the link is pasted into the Devpost form and at the top of the README.
