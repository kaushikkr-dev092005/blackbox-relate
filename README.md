# Blackbox.relate

**[Watch the demo video](https://youtu.be/Xn2fijdBsYw)** · **[Open the live demo](https://kaushikkr-dev092005.github.io/blackbox-relate/)** (GitHub Pages, no sign-in)

**A flight recorder and causal time machine for multi-agent coding runs, built on [Relate](https://relatedb.ai) by Neo4j.** Several agents work on one codebase. Everything they read, write, run and get rejected for becomes one Relate graph. A guard backed by that graph **rejects** a harmful edit before it lands (act 1, shown with scripted agents), and a causal event graph **explains** a run afterwards: who broke the build, which reads were stale, what was wasted, and what a counterfactual replay would have changed (act 2).

[![CI](https://github.com/kaushikkr-dev092005/blackbox-relate/actions/workflows/ci.yml/badge.svg)](https://github.com/kaushikkr-dev092005/blackbox-relate/actions/workflows/ci.yml) MIT licence · Relate pinned at 1.5.0 · Python 3.11+ · no LLM, no API key, works offline

## Which Agent Erased the Fix?

**[Open the incident view](https://kaushikkr-dev092005.github.io/blackbox-relate/incident.html)** (no sign-in, works offline after setup). It opens on one question: *two agents broke five tests, which decision would you change?* Pick one of four recorded decisions and the page shows the failing test, the edited lines, the test outcomes that change, the dependency path, and the exact Cypher. Every number below is a result computed from `stores/trace.rl`; `tests/trace/test_incident.py` asserts the same numbers against the store.

| Choice | Final failures | Named test changes | Original events re-executed / reused / removed / inserted | Events in the replay |
|---|---:|---|---|---:|
| Original recording | 5 of 42 | none | not a replay | 150 |
| Refresh Ada's read | 4 of 42 | `tests/test_unit_price_validation.py::test_negative_unit_price_is_rejected` | 18 of 150 (12.0%) / 132 / 0 / 3 | 153 |
| Correct Cy's helper call | 1 of 42 | `tests/test_payments.py::test_installments_sum_to_total`<br>`tests/test_report.py::test_render_report_lists_totals`<br>`tests/test_report.py::test_revenue_summary_counts_invoices`<br>`tests/test_report.py::test_revenue_summary_subtotal_with_half_cent_invoice` | 78 of 150 (52.0%) / 72 / 0 / 0 | 150 |
| Apply both corrections | 0 of 42 | `tests/test_payments.py::test_installments_sum_to_total`<br>`tests/test_report.py::test_render_report_lists_totals`<br>`tests/test_report.py::test_revenue_summary_counts_invoices`<br>`tests/test_report.py::test_revenue_summary_subtotal_with_half_cent_invoice`<br>`tests/test_unit_price_validation.py::test_negative_unit_price_is_rejected` | 83 of 150 (55.3%) / 65 / 2 / 3 | 151 |

Reproduce a row from a clean checkout, in a temporary store that never touches the committed one (names already in the store are never reused):

```bash
python -m blackbox reproduce both          # original | ada | cy | both ; add --full to re-execute everything from scratch and compare
```

```text
REPRODUCE  both  (Apply both corrections)
  store: <temporary store, deleted afterwards>
  Both decisions above, replayed together.
  forked planted as fix-both, replayed as fix-both-replay
  re-executed 83 of the 150 original events (55.3%), reused 65, 2 no longer occur, 3 inserted; the replay has 151 events
  final test run: 0 failing of 42
    tests/test_payments.py::test_installments_sum_to_total: fail -> pass
    tests/test_report.py::test_render_report_lists_totals: fail -> pass
    tests/test_report.py::test_revenue_summary_counts_invoices: fail -> pass
    tests/test_report.py::test_revenue_summary_subtotal_with_half_cent_invoice: fail -> pass
    tests/test_unit_price_validation.py::test_negative_unit_price_is_rejected: fail -> pass
  recorded history intact (hash chain): yes
  same result as the committed fixture: yes
```

**Can the verdict itself be trusted?** An older rule called a write a lost update whenever it cited a read that another agent's write had since replaced. That is a fact about *order*. The write may still have kept the other agent's change. `blackbox hazards` now decides three things separately: whether the read was current, what the written bytes did to each intervening change, and what is true at the end. Three tiny edit logs show it:

| Case | Read freshness | Effect at the write | State at the end | Conclusion |
|---|---|---|---|---|
| Real loss (`config-lost`) | outdated | removed | still missing | lost update |
| Preserved change (`config-kept`) | outdated | preserved | preserved | stale read preserved |
| Evidence withheld (`config-withheld`) | insufficient | not assessed | unknown | unassessable |

**More evidence, each with its limits stated:** [instrumented capture](docs/CAPTURE.md) (a labelled fixture bundle, and five recorded real-agent trial bundles: [what they show and do not show](docs/MILESTONE.md)), [pre-edit coordination](docs/COORDINATION.md) (`check_edit`, claims, policy `claims-policy/1`), [impact of a change](docs/IMPACT.md) ([browser view](https://kaushikkr-dev092005.github.io/blackbox-relate/impact.html)), [three evaluations with raw results](docs/EVALUATIONS.md), and [what is implemented, executed and verified](docs/FEATURE_MATRIX.md). `python -m blackbox bundle incident` writes a portable evidence bundle and `bundle verify` checks it.

**Real agents, one small trial (a six-test project, not the 42-test replay above).** Four fresh Claude Code sessions, two with the guard off and two with enforcement on, got the same two tasks on the same file. With the guard off, agent B wrote from an outdated read and erased agent A's change while all six tests in the landed workspace still passed. With enforcement on, Blackbox held B's claim, A's change survived, and B's task was left unfinished; the landed workspace also passed all six tests. The two proposals, combined, conflicted before the named test could run (three collection errors), and B proposed nothing in the guard-on arm, so **regression prevention is unproven**. No edit was held, so unnecessary edit holds are **N/A**. [Every number, the protocol and the verdicts](docs/MILESTONE.md) · rerun offline: `python -m blackbox milestone all`.

**Start with the overwrite.** Open the trace at event 57. Ben has just written a fix. Ada's edit at 138 uses her earlier read and discards it. Open the fork comparison to see which test passes when she refreshes that read. [Inspect event 57](https://kaushikkr-dev092005.github.io/blackbox-relate/trace.html#mode=hazards&sel=57) · [Compare the replay](https://kaushikkr-dev092005.github.io/blackbox-relate/trace.html#mode=compare&run=fix-race-replay)

[Explore the judge walkthrough](#judge-walkthrough) · [Open the guard demo](https://kaushikkr-dev092005.github.io/blackbox-relate/) · [Investigate your own trace](#investigate-your-own-trace)

![The guard viewer at the moment the guard rejects step 8: isometric workflow, gate, guard prism, graph evidence in the inspector](docs/img/workflow-guard-moment.png)

![The recording stepped through from step 1 to step 10](docs/media/viewer.gif)

*Both images are real states of the real viewer, captured by [`scripts/capture_screenshots.py`](scripts/capture_screenshots.py); nothing is mocked.*

## Why this exists

Engineers who run several coding agents in parallel get flat logs and silent overwrites. Two things go wrong, and one tool does not fix both:

| | The question | What answers it here |
|---|---|---|
| **Act 1: prevent** | "Will this edit break something far away?" | a **guard** that walks `CALLS` and `COVERS` in the graph, runs only the affected tests on a scratch copy, and rejects the edit with the path that explains why |
| **Act 2: explain** | "Who broke the build? Which read was stale? How much work was wasted? What if the agent had not made that mistake?" | an **event graph** with `DERIVED_FROM` causal edges: blame, hazards, fork and incremental replay, a waste score, and a hash chain |

## Try it in 60 seconds

Needs Python 3.11+ and Git. It does not need the Relate CLI, Node, a browser extension or any key.

```bash
git clone https://github.com/kaushikkr-dev092005/blackbox-relate.git && cd blackbox-relate
pip install -e .
python -m blackbox verify --store stores/trace.rl --pin stores/trace.pins.json   # 11 hash chains + pinned heads
python -m blackbox blame planted                                                  # who broke the build, with evidence
python -m http.server 8000                                                        # then open http://localhost:8000/viewer/
```

## Investigate your own trace

**Independent example.** Two consecutive Dependabot updates in GitHub's `actions/checkout` repository edited the same workflow. Query all three file versions to see whether the second update preserved the first. Then compare that result with what Git actually recorded about the bot's reads. The case study includes the upstream commits, a portable capture, the query and a one-command adapter for a local checkout. [Inspect the Dependabot trace](docs/DEPENDABOT_TRACE.md)

**Did either edit use an outdated read?** Record the two changes to a server configuration, then open the resulting store in a second process.

```sh
python -m blackbox record --events examples/config-race.json --store runs/config.rl
python -m blackbox edit-bases config-race --store runs/config.rl
```

Edit 3 used the current version. Edit 4 used read 1 and base version 0 after the file reached version 1. A missing observed version, write base or read reference yields **insufficient evidence**. To investigate your own run, replace the example with an ordered log from your tool. [Example JSON](examples/config-race.json) · [Event format](docs/EDIT_TRACE.md)

### Read the evidence in the example

| Edit | Agent | Cited read | Observed version | Write base | Head before write | Finding |
|---|---|---|---|---|---|---|
| 3 | ops | 2 | 0 | 0 | 0 | current read |
| 4 | release | 1 | 0 | 0 | 1 | outdated read |

Both agents read `workers=2`. The ops agent increases the worker count to 4. The release agent then adds a port using its earlier copy, which restores the count to 2. The importer stores the initial text, each resulting version, the declared write base and the read reference in the same hash-chained run. You can inspect the store again after the capturing process exits.

Run `python examples/capture_config.py` to reproduce the input from real reads and writes in a temporary directory. In a copy of the example JSON, remove `base_version` from edit 4 and import it with a different `--run` ID. The same question now reports **insufficient evidence** for edit 4. The sequence still shows two writes, but the second write's base is unknown.

## Judge walkthrough

The chapter guide follows the original incident and each reviewed change. The video is on YouTube: [https://youtu.be/Xn2fijdBsYw](https://youtu.be/Xn2fijdBsYw). The browser demos and reproduction commands below are available now.

| Time | What to watch |
|---|---|
| 0:04 | The guard rejects the shared-helper edit and displays the path to the protected rule. |
| 0:10 | The call-site fix lands. All 40 tests pass. |
| 0:15 | Cypher ranks the writes behind the failing test run. |
| 0:20 | The graph connects Ada's read, Ben's intervening edit and Ada's overwrite. |
| 0:27 | A fork re-executes 18 events and reveals which test changes result. |
| 0:34 | A configuration trace from another workspace identifies an outdated read. |
| 0:42 | The passing control displays its final status. A separate question lists contributing writes. |
| 0:50 | The three guard regressions exercise timeout, collection failure and empty selection. |
| 0:59 | A renamed pin exposes both a missing and an unpinned run. A subset check still succeeds. |
| 1:08 | The real three-agent demo completes with a dead proxy in the environment. |
| 1:15 | Reopening a trace with an omitted write base produces **insufficient evidence**. |

### Reproduce each reviewed change

After installation, use these commands and viewer actions to inspect the same evidence yourself.

| Reviewed change | How to see it | What to look for |
|---|---|---|
| Guard decisions | Run `python -m pytest -q tests/test_guard.py`. In the guard viewer, press **G** to inspect the recorded breach. | An assertion failure in a locked test records a rejection and its call path. Timeout, collection failure and empty selection each leave a pending proposal. The tests inspect both the file bytes and the absence of a `MODIFIED` edge. |
| Clean-run blame | Open **Ask**, choose **Who broke the build?**, then switch from `planted` to `control`. | The planted run ranks edit 138 first. The control says **Final test run passed.** Choose **Which changes contributed to this run?** to inspect its six upstream writes. |
| Whole-store verification | Run `python -m blackbox verify --store stores/trace.rl --pin stores/trace.pins.json`. In a copy of the pins, rename `control` to `absent` and repeat with that file. | The shipped pins match eight runs. The second invocation reports `absent` missing and `control` unpinned and exits with a failure. Adding `--run planted` limits the check to its chain and pin. |
| First run behind a proxy | Run `python -m pytest -q tests/test_demo_e2e.py` with the Relate CLI on PATH. | The test sets an unreachable HTTP proxy, clears its bypass list, starts all three agents, verifies their recorded steps and checks the final suite result. |
| Bring your own trace | Follow [Investigate your own trace](#investigate-your-own-trace) above. | The read, declared base and replaced version are visible for each edit. The incomplete example demonstrates how the answer changes when evidence is missing. |

## Use case

**Problem.** Two agents edit related code, a fix in a shared helper quietly breaks a rule in another module, one agent overwrites another's work from an out-of-date read, a third retries the same failing call forty times. The log is flat, so nobody can say who did what, what depended on it, or which of it mattered.

**User.** A platform engineer wiring agents into CI, a reviewer who wants an audit trail on a pull request, an auditor agent that must answer questions about a past run.

**Which relationships matter.** The value is in how things connect: which tests **cover** which symbols; which agent **performed** which event; which event **derived from** the output of which earlier event; which file version a read **observed** and which write **superseded** it; which invariant **protects** which symbol.

**Why a graph, not vector search.** Vector search finds similar text. It cannot answer *"which events does this write depend on, and which later events depend on it?"* (a transitive closure over `DERIVED_FROM`), nor *"which symbols modified by agent A sit within 3 call hops of failing test T and inside an invariant locked by agent B?"* ([Q2](#act-1-prevent-the-guard)). Those are one Cypher statement each in Relate.

## How it uses Relate

- **Mode:** two stores, both **single `.rl` files**: [`stores/trace.rl`](stores/trace.rl) (act 2, 11 runs, 3240 KB) and [`stores/demo-flight.rl`](stores/demo-flight.rl) (act 1, 76 KB). A **directory store** (`runs/live/`) exists only while the guard demo is running.
- **Why this mode:**
  - *Single file* is one portable artefact a judge can inspect, diff, attach to a ticket or hand to a read-only auditor agent. `relate clone` produces it.
  - *Directory while running* because `--read-only=live` can follow a writer only on a directory store (a `.rl` is locked whole by its writer). Both facts are tested (`tests/test_live_follow.py`).
- **What the graph models** (full schema with a diagram: [`docs/SCHEMA.md`](docs/SCHEMA.md)):
  - *Event graph:* `Run -HAS_EVENT-> Event`, `Agent -PERFORMED-> Event`, `Event -NEXT-> Event`, **`Event -DERIVED_FROM {rule}-> Event`**, `Event -READ / WROTE-> FileVersion`, `FileVersion -SUPERSEDES-> FileVersion`, `Event -TRIGGERED {result}-> Test`, `Run -FORKED_FROM {at_seq}-> Run`, and hazards written back as `STALE_READ`, `CLOBBERED`, `Loop -REPEATS->`.
  - *Guard graph:* `File`, `Symbol`, `CALLS`, `TestCase -COVERS-> Symbol`, `Agent -EXECUTED-> Step`, `Step -PROPOSED / MODIFIED-> Symbol`, `Invariant -PROTECTS-> Symbol`, `Step -BLOCKED_BY {hops, path}-> Invariant`.
  - Every event carries `seq`, a global counter. **The world at time `t` is everything with `seq <= t`**, which is what both viewers' sliders query.

## Setup and run

```bash
# 1. Python project (Relate's Python package, the MCP SDK, coverage.py and pytest, all pinned)
pip install -e .
# 2. Only for `demo` (act 1 from scratch) and the auditor example: the Relate CLI
curl -sSfL https://relatedb.ai/install.sh | bash        # macOS / Linux
irm https://relatedb.ai/install.ps1 | iex                # Windows PowerShell; then open a NEW terminal
```

| Goal | Command | Needs |
|---|---|---|
| Rebuild the act 2 store from real executions (about 40 s) | `python scripts/build_trace_store.py` | Python |
| Record the planted scenario | `python -m blackbox record --scenario planted --run mine --store runs/mine.rl` | Python |
| Act 1 from scratch (three agent processes, about 15 s) | `python -m blackbox demo` | Relate CLI |
| Everything a fresh clone must pass | `python scripts/verify_all.py` (or `make verify`) | Relate CLI |
| Viewers locally | `python -m http.server 8000`, open `/viewer/` and `/viewer/trace.html` | any browser with WASM |
| Open the store in Neo4j Browser | `relate serve --bolt --database stores/trace.rl --read-only` | Relate CLI, see below |
| Regenerate screenshots | `python scripts/capture_screenshots.py` | Node, Chrome, Pillow |

**Neo4j Browser.** Bolt serving works (`relate serve --bolt`), and the `neo4j` Python driver 6.4.1 connected and ran Cypher against it. The Neo4j Browser *web UI* itself was not tried, and `relate pull` / `push` were not run (no Neo4j instance here). Details: [`docs/RELATE_NOTES.md`](docs/RELATE_NOTES.md).

**An auditor agent over a recording** (read-only; the write tool does not exist): `relate serve --read-only --mcp stdio --database stores/trace.rl`. It exposes exactly `read_cypher` and `get_schema` (`tests/test_auditor_mcp.py`). The Relate CLI sends anonymous usage metrics unless `DO_NOT_TRACK=1`; this project's own invocations set it.

## Where the data lives

| Path | What |
|---|---|
| `stores/trace.rl` | **Act 2**: 11 runs in one Relate single-file store: the recorded `planted` run, the clean `control`, three forks and their incremental replays, and three small edit logs (`config-lost`, `config-kept`, `config-withheld`) that are the controls for the lost-update verdict. Inspect with `relate --database stores/trace.rl --read-only`, Python (`relate.connect(path, read_only=True)`), or the auditor command above. |
| `stores/trace.pins.json` | The hash-chain head of every run, pinned. `verify --pin` reports missing runs, unpinned runs, and changed heads. Add `--run ID` to check a subset. |
| `stores/demo-flight.rl`, `stores/demo-flight.graph.json` | **Act 1**: the guard recording and its JSON projection. |
| `viewer/data/` | The trace store exported for the browser (`scripts/export_viewer_data.py`; tests fail if it drifts from `stores/trace.rl`). `native/` is the store itself in Relate's JSON snapshot codec; the viewer writes it into an OPFS store and opens it, so the browser queries the real store. `trace.graph.json` is the fallback, shown in the viewer's badge when used. |

A raw `.rl` cannot be opened directly in the browser (spike S5 tried; it opened empty), so the viewers use the snapshot that `relate clone --to-snapshot-format json` writes. That loader relies on the OPFS layout of `@relate/relate-wasm` 1.5.0, which is not a documented API; it checks the version and the loaded counts and falls back visibly otherwise ([`docs/RELATE_NOTES.md`](docs/RELATE_NOTES.md) section 6).

## What you can ask the graph

**Honest framing first.** The agents are **scripted, deterministic policies: no LLM, no API key, no network**. Their decisions and messages are authored. The file operations, file versions, `pytest` runs, timestamps, durations and hashes are real, executed by `record`. The three failure modes in `planted` are planted on purpose; `control` is the same sprint without them and every detector stays silent on it. Tokens and cost are **not recorded** because there are none. Causality is **inferred from recorded data flow, not proven** ([`docs/CAUSALITY.md`](docs/CAUSALITY.md)).

The `planted` run: three agents (ada, ben, cy), 150 events, 22 file versions, 238 `DERIVED_FROM` edges, one stale read, one doom loop and one invented API.

```text
config-kept            imported      4 events  scenario=blackbox-edits/1
config-lost            imported      4 events  scenario=blackbox-edits/1
config-withheld        imported      4 events  scenario=blackbox-edits/1
control                control     103 events  scenario=sprint-control
fix-both               fork        150 events  scenario=sprint-planted  forked from planted at seq 20
fix-both-replay        replay      151 events  scenario=sprint-planted  forked from fix-both at seq 20
fix-hallucination      fork        150 events  scenario=sprint-planted  forked from planted at seq 20
fix-hallucination-replay replay      150 events  scenario=sprint-planted  forked from fix-hallucination at seq 20
fix-race               fork        150 events  scenario=sprint-planted  forked from planted at seq 37
fix-race-replay        replay      153 events  scenario=sprint-planted  forked from fix-race at seq 37
planted                recorded    150 events  scenario=sprint-planted
```

![The causal cone of event 138: purple = what it depended on, red = what depended on it](docs/img/causal-cone.png)

### Blame: who broke the build

`blackbox blame planted` ranks candidate root causes by transparent evidence (clobbered another agent's write, introduced an API the runtime reported missing, data-flow reach, hop distance). It does not claim one proven cause. Cones use `SHORTEST 1 (a)-[:DERIVED_FROM]->+(b)`; an unbounded `*` enumerates paths and never finished on this graph (11,387 paths within 14 hops of one commit).

```text
BLAME  run=planted  target=#150 commit git_commit by ada [red]

Ancestor cone (what influenced it): 135 events  (36 tool_call, 33 tool_result, 21 message, 16 file_read, 11 file_write, 9 test_run, 9 error)
  by agent: ada 38, ben 36, cy 61
Descendant cone (blast radius):     0 events  (none)

Root-cause CANDIDATES (5 file writes in the cone; top 3 by recorded evidence):
  1. #138 ada wrote ledger/lineitem.py -> planted:ledger/lineitem.py@v2   (score 6.7)
       - wrote from an outdated read (v0) and removed ben's change from #57 (CLOBBERED); end state: still missing
       - reaches the target only through the workspace (the tests ran in a tree containing this write)
       - 1 causal hop from the target
       causal path: 150 ada commit git_commit  <-  138 ada file_write ledger/lineitem.py   [workspace]
  2. #68 cy wrote ledger/report.py -> planted:ledger/report.py@v1   (score 6.1)
       - introduced a call to `round_half_up_cents`, which the runtime reported missing in 9 failing results (first at seq 73)
       - reaches the target through a data-flow edge (not only because the tests ran in a tree containing it)
       - 3 causal hops from the target
       - the same bad call is repeated in 6 more write(s): seq 113 (cy, ledger/report.py), seq 129 (ben, ledger/payments.py), seq 104 (cy, ledger/report.py), seq 95 (cy, ledger/report.py), seq 86 (cy, ledger/report.py), seq 77 (cy, ledger/report.py)
       causal path: 150 ada commit git_commit  <-  113 cy file_write ledger/report.py  <-  69 cy tool_result write_file  <-  68 cy file_write ledger/report.py   [workspace, dataflow, result]
  3. #57 ben wrote ledger/lineitem.py -> planted:ledger/lineitem.py@v1   (score 3.4)
       - was itself lost to a later clobbering write
       - reaches the target only through the workspace (the tests ran in a tree containing this write)
       - 2 causal hops from the target
       causal path: 150 ada commit git_commit  <-  138 ada file_write ledger/lineitem.py  <-  57 ben file_write ledger/lineitem.py   [workspace, supersedes]

Note: Candidates are ranked by recorded evidence; causality is inferred from data flow (docs/CAUSALITY.md). This is not a single proven root cause.
```

### Hazards: stale reads, clobbers, loops, invented APIs

A stale read is a fact about **order**; a lost update is a fact about **content**. `hazards` answers three questions separately for every file write: was the read it was built on *current*, *outdated* or *insufficient* evidence; what was the *effect at the write* on each change that landed in between (preserved, removed, partial or indeterminate, compared byte for byte); and what is the *state at the end* (still missing, restored, partially restored). Only an outdated read whose write removed content is reported as `CLOBBERED`. An outdated read that kept the other agent's change is a low-severity `STALE_READ` and accuses nobody, and a write without a recorded read or base is reported as *could not be assessed*, which is not the same as clean. This is the query behind the browser's "Which reads were stale, and was anything lost?" question. [Detector queries](docs/QUERIES.md)

```cypher
MATCH (r:Event {run: $run, kind: 'file_read'})-[s:STALE_READ]->(w:Event {run: $run})
MATCH (ed:Event {run: $run, kind: 'file_write', agent: r.agent})-[:ASSESSED]->(a:Assessment {freshness: 'outdated', read_seq: r.seq})
WHERE a.write_seq = ed.seq AND s.write_seq = ed.seq
RETURN r.seq AS read_seq, r.agent AS reader, s.stale_version AS stale_version, w.seq AS overwritten_at, w.agent AS other_agent,
       s.lost_version AS lost_version, ed.seq AS write_seq, s.effect AS effect, s.end_state AS end_state, s.severity AS severity
ORDER BY read_seq, overwritten_at
```

```text
HAZARDS  run=planted
  CLOBBERED [high]  ada read planted:ledger/lineitem.py@v0 at #39; ben replaced it with planted:ledger/lineitem.py@v1 at #57; ada then wrote planted:ledger/lineitem.py@v2 at #138 (81 events later) and removed that change (lost '        validation.require_non_negative(money.to_decimal(unit_price))'). End state: still missing
  LOOP [high]  cy hit the same failing call with the same failing result 6 times (events #73, #82, #91, #100, #109, #118)
  HALLUCINATED_API  `round_half_up_cents` does not exist; introduced at #68 by cy, ben; reported missing 9 times (first at #73); present in 7 file versions
  assessed 5 of 10 file writes (4 clean; 1 lost update(s), 0 partial); 5 could NOT be assessed (see the reasons below), which is not the same as clean
    #77 cy wrote ledger/report.py: unassessable. the agent's read of this file is not recorded; the version the write was based on is not recorded
    #86 cy wrote ledger/report.py: unassessable. the agent's read of this file is not recorded; the version the write was based on is not recorded
    #95 cy wrote ledger/report.py: unassessable. the agent's read of this file is not recorded; the version the write was based on is not recorded
    #104 cy wrote ledger/report.py: unassessable. the agent's read of this file is not recorded; the version the write was based on is not recorded
    #113 cy wrote ledger/report.py: unassessable. the agent's read of this file is not recorded; the version the write was based on is not recorded
```

![Hazard overlay: the stale read from 39, the clobber by 138, the six-event loop](docs/img/hazards.png)

### Fork, intervene, replay incrementally, diff

`fork` copies a run at event N. `intervene` marks an event wrong. `taint` takes the descendant cone of that event by Cypher, and `replay` re-executes **only** the tainted events and reuses the recorded rest. Because the engine that records is the engine that replays, an untainted event whose inputs changed raises `ReplayLeak`: a missing causal edge. Replay is therefore also a completeness test of the graph. Incremental and full re-execution agree event for event in all three counterfactuals.

| Counterfactual | Fork at | Events re-executed | Reused | Result |
|---|---|---|---|---|
| `fix-race` (ada does not write from the stale read) | #37 | 18 of 150 (12.0%) | 132 | 1 test flips to pass, 4 failures remain |
| `fix-hallucination` (cy does not invent the API) | #20 | 78 of 150 (52.0%) | 72 | 1 failure remains |
| `fix-both` | #20 | 83 of 150 (55.3%) | 65 | all green, 5 tests flip |

```text
DIFF  planted  ->  fix-race-replay

Replay cost (events of the original run, 150): 18 re-executed (12.0%), 132 reused, 0 no longer occur; plus 3 inserted. The replay has 153 events (18 + 132 + 3).
Recorded outputs (a different question from cost: did an event's output change?): 138 identical, 12 changed, 0 removed, 3 added  (A has 150 events, B has 153)

Test outcome flips (final test run):
  tests/test_unit_price_validation.py::test_negative_unit_price_is_rejected: fail -> pass

Final file versions that differ:
```

![Fork split view: the recording above, the replayed counterfactual below, coloured by the diff](docs/img/fork-split-view.png)

### Waste: what did not contribute

Classes by Cypher over the causal graph: **contributing** (in the data-flow ancestor cone of the final commit or of a final file version), **no-op** (a write that changed nothing, a test re-run on an identical tree at least three times), **reverted** (clobbered by another agent from a stale read), **unused** (a baseline, not a verdict: the clean control has 14). Only measured fields are summed; wall time covers file operations and test runs only. `waste --explain` gives the reason for every excluded event.

```text
WASTE  run=planted
  NO-OP (objectively wasted: unchanged writes and repeated identical test runs): 40 of 150 events (26.7%), 10 of 38 tool calls, 3065 of 6971 ms of measured wall time (44.0%)
  REVERTED (changes another agent's write discarded): 3 events
  UNUSED (not upstream of the final outcome by data flow; may be legitimate verification, so a baseline, not a verdict): 9 events
  (tokens and cost are not recorded: the agents are scripted; wall time covers file operations and test runs only)

  agent   events  wasted      %    no-op  reverted  unused    wasted ms
  ada         39       0   0.0%        0         0       0            0
  ben         43      11  25.6%        0         3       8          650
  cy          68      41  60.3%       40         0       1         3065
```

![Waste heatmap](docs/img/waste-heatmap.png)

### Tamper-evident hash chain

Each event stores `hash = sha256(canonical_json(core fields) || prev_hash)`. `verify` reports the first broken event. The head of every run is pinned in `stores/trace.pins.json` and checked in CI. **This is tamper-evident, not tamper-proof:** someone who rewrites a whole chain consistently is only caught by the pin, and tests demonstrate that limit (12 single-edit attacks are caught at the right event; a consistent rewrite passes without the pin and fails with it).

```text
OK        config-kept           4 events  head 3a5cf78ab8e75b55...
OK        config-lost           4 events  head 11cf8aa902982884...
OK        config-withheld       4 events  head ac22c4c7edb6cb9a...
OK        control             103 events  head a95888966676a819...
OK        fix-both            150 events  head 600d7180e3489151...
OK        fix-both-replay     151 events  head 22a91d191bc66050...
OK        fix-hallucination   150 events  head 13462087baad78cb...
OK        fix-hallucination-replay  150 events  head 5988ae35326f80aa...
OK        fix-race            150 events  head b1ef96a234098ec6...
OK        fix-race-replay     153 events  head 656ee3415b8280a4...
OK        planted             150 events  head 83a4402d5454b06f...

verify: 11/11 runs intact
pinned head hashes from trace.pins.json: all match
```

### Ask the graph (in the browser)

Eight canned questions ("Who broke the build?", "What is the blast radius of event N?", "Which reads were stale?", "How much work was wasted?" and four more) show the **exact Cypher next to the result**. The text lives in [`blackbox/trace/questions.py`](blackbox/trace/questions.py), is shipped to the browser as `viewer/data/questions.json`, and the Python tests pin the same answers.

![Ask the graph: the exact Cypher, then the rows, computed in the browser by Relate WASM](docs/img/ask-the-graph.png)

### Act 1: prevent (the guard)

A small invoicing library, [`demo-target/`](demo-target) (14 modules, 40 tests), is deliberately broken: four tests fail for one reason (`line_total` promises half-up rounding but calls a shared helper that rounds half-even). The obvious fix, in the shared helper, would turn those four green and silently break tax and currency rules elsewhere.

| seq | agent | what happens |
|---|---|---|
| 1 | investigator | runs the tests: 36 pass, 4 fail |
| 2 to 3 | investigator | asks the graph which symbols all four failing tests execute, inspects them, publishes a low-confidence hypothesis |
| 4, 5 | investigator | **locks two invariants**: tests that pin half-even rounding on `currency.convert` and `tax.tax_amount` |
| 6 | investigator | publishes the root cause (confidence 0.85) |
| 8 | patcher | proposes the obvious fix in the helper. The **guard rejects it** (`INVARIANT_BREACH`) with the call path that explains why |
| 9 | patcher | proposes the call-site fix; the guard accepts it |
| 10 | verifier | runs the full suite: 40 pass |

The flagship query (Q2): symbols an agent modified that sit within 3 call hops of a failing test and inside an invariant locked by another agent. It returns 8 rows on the recording.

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

The other four presets (`python -m blackbox query Q1 --show`; plans with `EXPLAIN` in [`docs/QUERY_PLANS.md`](docs/QUERY_PLANS.md)) cover blast radius, root-cause chain, hybrid recall (a vector index plus traversal in one statement) and a conflict audit. Relate's `SEARCH` is an **exact scan** over the indexed vectors, not an approximate index, and the plan shows it. The viewer's typed-text variant of Q4:

```cypher
MATCH (h:HistoricalIncident)
SEARCH h IN (VECTOR INDEX incident_embedding FOR $q LIMIT $k) SCORE AS score
RETURN h.id AS incident, h.title AS title, round(score, 3) AS score, h.fix_summary AS fix, h.synthetic AS synthetic
ORDER BY score DESC
```

`python -m blackbox timeline` on the committed recording:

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

`python -m blackbox verify` (12 assertions about the recording; each can fail, and `tests/test_export.py` proves it by tampering):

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

## For judges

| Rubric | Weight | Where to look |
|---|---|---|
| **Relate and connected context** | 30 | Every feature is Cypher over one graph: transitive cones with `SHORTEST`, quantified paths in the guard, `EXISTS` subqueries in hazards, a vector index plus traversal in one statement, `EXPLAIN` plans, `clone`, read-only and live-follow opens, Bolt and MCP serving, and **Relate WASM opening the committed store itself** in the browser. [`docs/RELATE_NOTES.md`](docs/RELATE_NOTES.md) lists what was probed (34 probes, 33 work) and what failed. |
| **Functionality and completeness** | 25 | Real recorded runs, not fixtures; fork, replay and diff agree with full re-execution; `scripts/verify_all.py` re-runs everything in a fresh clone; a Python test suite plus two browser suites in real Chrome; CI on Linux, macOS and Windows. |
| **Usefulness** | 20 | Import a trace from your tooling, hand the store to a reviewer, and identify which edit used an outdated read. The example and CLI report the read, base, and previous head for each write. |
| **Documentation and reproducibility** | 15 | This README; [SCHEMA](docs/SCHEMA.md), [CAUSALITY](docs/CAUSALITY.md), [QUERIES](docs/QUERIES.md), [REPLAY](docs/REPLAY.md), [ARCHITECTURE](docs/ARCHITECTURE.md), [AUDIT](docs/AUDIT.md). Every number above is printed by a command shown next to it; the README itself is generated from the code and a test fails if it goes stale. |
| **Creativity** | 10 | A flight recorder whose replay *is* its graph-completeness test; waste and blame computed from recorded data flow; tamper-evident chains; an isometric workflow view of the run. |

Mandatory items: public repository with topic `relate` ([link](https://github.com/kaushikkr-dev092005/blackbox-relate)); a persistent store you can inspect (`stores/*.rl`); Relate running (the viewers and `demo`); a demo video ([YouTube](https://youtu.be/Xn2fijdBsYw)).

## Architecture

```mermaid
flowchart LR
  subgraph rec["Recording (act 2): one engine"]
    S["scripted agents<br/>(real file ops, real pytest)"] --> E["engine: record / replay"]
  end
  E -->|"Events, DERIVED_FROM, versions"| T[("stores/trace.rl")]
  T --> C["blackbox CLI: blame, hazards, fork, replay, diff, waste, verify"]
  T -->|"relate clone to JSON snapshot"| D["viewer/data/native"]
  D --> W["Browser: Relate WASM in a worker<br/>opens the store, answers Cypher"]
  subgraph gd["Guard demo (act 1)"]
    I[investigator] & P[patcher] & V[verifier] -->|MCP| G["gateway: the single writer<br/>guard: STALE_BASE, INVARIANT_BREACH"]
  end
  G --> L[("runs/live/")] -->|"relate clone"| F[("stores/demo-flight.rl")]
  F --> W
```

Relate allows one writer process per store, so in act 1 agents never open the store: they call the gateway, which serialises writes behind a lock and commits each tool call as **one explicit transaction**. The honest summary is *N agent processes, one transactional writer*. No claim is made of concurrent writes to one file or ACID across processes. Reasoning behind each decision: [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).

## Honest limitations and roadmap

- **Scripted agents** in the recorded incident, the guard demo and the 42-test replay, stated above. They prove the recording, the analysis and the guard, not how any model behaves. The only real-model evidence is the small Claude Code trial in [docs/MILESTONE.md](docs/MILESTONE.md): two shared-file collisions on a six-test project, one tool, one model, no prevention shown. `replay --executor live` (re-running a real agent) is deliberately unimplemented and raises `NotImplementedError`.
- **Inferred causality.** `consumes` and `dataflow` edges are declared by each scripted step; a real agent would not report which context influenced an action. `workspace` edges over-approximate, so cones are upper bounds and blame returns ranked candidates, not a verdict.
- **Replay determinism** holds because the scenarios and the workspace are deterministic; the replay of a non-deterministic agent would not be reproducible.
- **One writer.** The gateway is a single process. `STALE_BASE` is tested, not shown in the live demo: the three agents never collide that way.
- **The historical incidents are synthetic** (12 invented rows, flagged `synthetic: true` everywhere). The embedding is feature hashing of words and n-grams: it measures shared words, not meaning, so the hybrid query shows retrieval plus traversal working, not semantic understanding.
- **Small, Python-only target**; call resolution is best-effort (13 calls unresolved and counted on the `Meta` node, not dropped).
- **Waste** reports events, tool calls, measured wall time and payload bytes. It never reports tokens or dollars. "Unused" is a baseline, not a verdict.
- **Browser:** only Chrome was tested. The native-store loader depends on `relate-wasm` 1.5.0's OPFS layout. `?native=0` forces the JSON fallback so that path stays tested.
- **Not tried:** `relate pull` / `push` (no Neo4j here), the Neo4j Browser UI, Firefox, Safari. No MCP tool pack or doom-loop alert was built (cut to protect everything above); the loop *detector* exists.
- **Roadmap:** an LLM-driven policy on the same gateway, a real embedding model for incident recall, an MCP tool pack (`who_touched`, `have_we_tried`, `claim_file`), more languages for the structure extraction.

A guard dry run reports **passed**, **failed**, **inconclusive**, or **no coverage**. A completed failure in a locked test blocks the edit. Other completed failures are listed on acceptance. An incomplete run or an empty test selection leaves the proposal pending and the working tree intact. Restore test execution or coverage, then propose the edit again.

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| Agents exit at startup behind a corporate proxy | Use the loopback URL printed by the gateway. The bundled agents connect to localhost directly even when HTTP proxy variables are set. Check that the server is running and the URL and bearer token match. |
| `storage locked`, or the CLI exits with **code 5** | Relate allows one writer process per store and something else has it open (a running `demo`, `serve`, or a `relate` session). Stop it. To read a store beside its writer use a **directory** store with `relate --read-only=live`. |
| `relate: command not found` | The CLI is not on `PATH`; on Windows open a **new terminal** after installing. `python -m blackbox doctor` checks. Only `demo`, `serve` and the auditor example need it. |
| A viewer shows "Loading..." forever | It was opened as a `file://` URL. Serve it: `python -m http.server 8000` in the repository root, then open `/viewer/`. |
| A viewer badge says "in-memory" or "JSON projection (fallback)" | OPFS is unavailable (private window, older browser) or another tab holds the store. Everything still works; the badge says which path is in use. |
| The page looks half old, half new after an update | A stale browser cache (GitHub Pages sends `max-age=600`). The deployed site stamps every asset URL with a content hash, so a hard refresh once is enough. |

## Tests, CI and reproducibility

```bash
python scripts/verify_all.py        # fresh clone + venv + pip install + demo + tests + verify; non-zero on any failure
python scripts/verify_all.py --here # the same checks in this working tree (what CI runs); also `make verify`
node viewer/test/browser.test.mjs   # guard viewer, in real Chrome (needs npm install in viewer/test; the viewer needs no npm)
node viewer/test/trace.test.mjs     # causal event graph, in real Chrome
```

CI ([`ci.yml`](.github/workflows/ci.yml)) runs the gate on Ubuntu (Python 3.11 and 3.12), macOS and Windows, plus both browser suites in Chrome against the repository layout and the assembled Pages site. It installs a **pinned** Relate CLI whose signature, version header and SHA-256 are verified ([`scripts/install_relate_ci.py`](scripts/install_relate_ci.py)). The transcript of a clean-clone run is in [`docs/CLEAN_CLONE.md`](docs/CLEAN_CLONE.md).

## Third-party code and disclosures

| Library | Version | Licence | Used for |
|---|---|---|---|
| Relate CLI, `relate-db` (Python) | 1.5.0 | Apache-2.0 | the database |
| `@relate/relate-wasm` | 1.5.0 | Apache-2.0 | the database in the browser (vendored) |
| Cytoscape.js | 3.35.0 | MIT | drawing graphs (vendored) |
| Inter, JetBrains Mono (woff2) | v20, v24 | SIL OFL 1.1 | typography (vendored, offline) |
| `mcp` | 1.30.0 | MIT | gateway and agent transport |
| `coverage`, `pytest` | 7.18.0, 9.1.1 | Apache-2.0, MIT | per-test coverage; the demo target's tests |

Development only: `playwright-core` 1.49.1 (browser tests) and Pillow (the GIF). Upstream URLs and SHA-256 of every vendored file: [`viewer/vendor/VENDOR.md`](viewer/vendor/VENDOR.md). No code was copied from other projects. No Relate logo or mascot is used. No personal data is in any store; `tests/test_no_personal_data.py` scans them and every tracked text file.

**AI use.** Built with an AI coding agent (Kiro, running Claude) from written briefs; see [`docs/AI_USE.md`](docs/AI_USE.md) and [`docs/PROMPTS.md`](docs/PROMPTS.md). The software uses no AI at runtime. **Licence:** [MIT](LICENSE).

## Repository layout

`blackbox/` (gateway, guard, seeder, CLI; `blackbox/trace/` is the causal event graph), `demo-target/`, `stores/`, `viewer/`, `scripts/`, `tests/`, `docs/`, `spikes/` (the throwaway probes behind `docs/SPIKES.md`).
