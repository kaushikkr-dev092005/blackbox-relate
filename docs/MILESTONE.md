# Real-agent coordination milestone

What was run with real coding agents, how to rerun it offline, and one verdict per claim. Everything is scoped to the trials listed here: two real Claude Code sessions per condition, one model, a six-test toy project.
Fixture and scripted results are labelled **controlled tests** and are not counted as real-agent evidence. The 42-test incident replay in the README is a different, scripted recording; the numbers below are not mixed with it.

## The verified four-session trial

Bundle: `evals/milestone/live-trial-ab99723/` (sealed; `FILES.sha256.json`). Four fresh Claude Code sessions, each with its own explicit session ID, no resume. Candidate revision `ab997239863d` (the revision the release was verified from).
An independent reviewer (Astra) rebuilt every tree and report from the recorded bytes, checked the four session IDs against the raw session records, and reran pytest; her findings are what is stated here.

Task: agent A adds thousands separators to `ledger.money.fmt`. Agent B adds `fmt_plain` to `ledger/money.py` (the same file) and uses it in `ledger/export.py`. Both start together; the gateway accepts no edit until both have read a file (a start barrier, identical in both conditions).
Named test: `tests/test_export.py::test_export_csv_row_has_three_columns`. Guard off exposes `read_file`, `edit_file`, `record_test_run`. Guard on adds `check_edit`, `claim_files`, `release_claim`, `renew_claim`, `claims_status`. Nothing else differs.

| | guard off | guard on (enforcement) |
|---|---|---|
| What happened | B wrote `money.py` citing base v0 while the head was v1, replacing A's version, then edited `export.py`. **B erased A's change.** | A's claim on `money.py` was granted. **Blackbox held B's claim** on `money.py` and `export.py`. B made no edit and stopped with a plan. **A's change survived; B's task remained unfinished.** |
| Tests on the landed workspace | all 6 pass | all 6 pass |
| A's requested change in the landed workspace | **absent** (`fmt(123450)` gives `1234.50`) | present (`1,234.50`) |
| B's requested change in the landed workspace | present | absent (nothing proposed) |
| A+B proposals combined | **conflict** at `ledger/money.py` line 14 before pytest imports anything: **3 collection errors, 0 failures, 0 passed. The named test never ran.** | not testable: B supplied no patch |
| Edit holds | none | none (the hold was on a claim, before any edit) |

What this does and does not establish:

- **Established:** with the guard off, a stale-base overwrite lost A's change and no repository test noticed. With enforcement on, Blackbox's recorded decision (claim held) left A's change in place and the landed workspace green.
- **Not established: regression prevention.** The off-arm proposals conflicted before the named test could run, so there is no failing test to prevent, and B supplied no on-arm patch, so the same proposals cannot be tested together in isolation. Regression prevention remains **unproven**.
- **Unnecessary edit holds: N/A.** Zero edit holds occurred, so there are zero eligible edit holds to judge. The one held claim cannot be judged either: it carried no patch.
- The cost of the hold is visible: B's task was left unfinished.

The guard-off A+B report (`guard-off/junit/A_plus_B.xml`) is kept byte for byte but is not well-formed XML (a privacy placeholder was written into a traceback). An independent, well-formed rerun with the same three collection errors sits beside it in `evals/milestone/live-trial-ab99723-addendum/` (hashes, origin revision, command and explanation in its README and `ARTIFACTS.json`).
The two guard stores of this trial were closed and archived privately by the reviewer; graph totals she checked against the exports (guard off 38 nodes and 30 edges, guard on 48 and 41) are reported here, the stores are not published.

## Four earlier trials (same harness, recorded before the verified one)

| bundle | task | what the guard did | result |
|---|---|---|---|
| `trial` | A and B edit different files, no barrier (sessions did not overlap) | allow, granted, released | both agents' changes landed in both conditions; all tests pass |
| `trial-barrier` | different files, barrier (sessions did not overlap) | allow, granted | same |
| `trial-barrier-overlap` | different files, barrier, sessions really overlapped | allow, granted, released | guard off: one transient state where the named test failed after B's first edit; B repaired it itself and the final tree passes. Guard on: no collision |
| `trial-shared-file` | same task as the verified trial (candidate `bb26c37`, earlier code) | guard on: B's claim held | the same outcome as the verified trial: guard off lost A's change with a green test suite; guard on held B's claim, A's change landed, B did nothing |

Across all five bundles: 0 merge-induced regressions (named test passes on base, A and B and fails on A+B), 0 pre-existing failures, 0 individual-agent failures, 0 edit holds. Two merge conflicts (the two shared-file guard-off runs), reported separately and never as regressions.
The one lost update was observed twice (once per shared-file trial) with the guard off.

## Protocol and disclosures

- Tool: Claude Code 2.1.332 (OAuth login), model `sonnet`, `--effort low`, `--max-budget-usd 1.5` per session. Agents see only the gateway's tools (Claude's built-in tools are removed); edits are restricted to `ledger/`.
- Barrier: with `--barrier` no edit is accepted until both sessions have read a file. Identical in both conditions. The first trial had none.
- `trial` and `trial-barrier` were recorded in Claude's `stream-json` output mode, which delayed the second session until the first finished (found with probes); their sessions did not overlap. The runner then switched to `--output-format json`. All bundles are kept.
- About 17 tiny diagnostic sessions were run while debugging the runner; none is used as a result. Session costs are in each `results.json` (the verified trial's four sessions cost USD 0.11).
- Added after seeing results: the requested-change checks (`blackbox/milestone.py` `INTENTS`) and the labels of the two lost updates in the attribution group. Both were written from the task prompts, after the first shared-file trial showed a lost update no repository test covers.
- Raw per-session transcripts shipped in the bundles are the runner's sanitised copies. Private material (the reviewer's working folder, closed guard stores, raw gate logs, unsanitised captures) is not in this repository.

## One command, no model credentials

```
python -m blackbox milestone all
```

In fresh processes: the 11-run store check, then for each bundle: verify `FILES.sha256.json`, rebuild base, A, B and A+B from the sanitised capture log, run the tests in disposable folders, run the requested-change checks, rebuild the landed-state timeline, compare with the recorded result, and write `evals/milestone/COMPARISON.md`. Exit code 0 means every condition matched.

```
python -m blackbox milestone check-store                              # check 1 only (evidence: evals/milestone/store-check.json)
python -m blackbox milestone reconstruct --bundles evals/milestone/live-trial-ab99723
python evals/milestone/run_trial.py --out DIR [--barrier] [--task shared-file]     # a NEW live trial; needs an authenticated `claude` CLI and spends model credits
python scripts/privacy_scan.py                                        # every reachable commit: machine names and private paths
```

A bundle holds `results.json` (session IDs, prompts, command lines, measurement), `base-tree/`, `<condition>/capture.jsonl` (reads with versions, edits with cited bases, barrier and request records), `decisions.json` (guard decisions), `junit/*.xml` (raw test reports for base, A, B, A+B and the landed tree), `landed/` and sanitised `transcripts/`.

## The 11-run store

Evidence `evals/milestone/store-check.json`. `verify` in a fresh process: 11/11 runs intact, pinned heads match, run IDs equal the 11 pin IDs, the original eight heads equal those of the baseline. Controls: `config-kept` (expected and observed `stale_read_preserved`: one STALE_READ edge, zero CLOBBERED), `config-lost` (`lost_update`: one STALE_READ and one CLOBBERED), `config-withheld` (`unassessable`).
Two rebuilds of the derived hazard edges on a disposable copy, with a close and reopen between, gave identical edge sets, verdicts and event-chain heads.

## Verdicts

| Claim | Verdict | Scope |
|---|---|---|
| The 11-run store verifies; the preserved-edit control has one STALE_READ and no CLOBBERED edge, the true-loss control one CLOBBERED edge, before and after rebuilds | **verified** | the committed store |
| A matched guard-off/guard-on trial with two genuine sessions per condition was captured | **verified** | five bundles, Claude Code only, one model; the first two without overlap |
| Breakage can be measured independently of the guard and reproduced offline | **verified** | 12 controlled tests plus reconstruction of all recorded conditions |
| Parallel agents produced a merge-induced regression | **not observed** | 0 in 10 conditions; two merge conflicts reported separately |
| Blackbox held a claim and the other agent's change survived (guard on), where the guard-off run lost it | **verified for two matched trials** | two shared-file trials; one run per condition each; the cost was B's unfinished task |
| The guard prevented a regression | **unproven** | no failing named test existed to prevent; no on-arm patch from B |
| A hold was necessary or unnecessary | **N/A** | zero edit holds, zero eligible edit holds |
| Blackbox's verdict identifies the real lost update | **verified for those two writes** | two positives in 21 real writes, no false accusation; the order-only rules find them too. Not a detection rate |

Not shown: that the guard reduces breakage as measured by the repository's tests (no test failed in any final tree); behaviour of any other model; behaviour on real-sized projects.

## Limitations

- `capture.to_edits` treats only read tokens as served bases; an edit citing the token returned by its own previous edit has no `read_seq` and the verdict abstains. One real write is affected.
- `edit_file` replaces whole files, so a landed file is last-writer-wins. The hypothetical A+B uses git's three-way merge, which conflicts on adjacent hunks that a person would merge in seconds.
- `check_edit` answered `allow` to both agents because neither had claimed yet; the hold came from `claim_files`. Claims are advisory except at the gateway's `edit_file`, which refuses a path another session holds.
- Identity is the `session` argument of each call, told to the agent in its prompt; the gateway cannot tell an agent that calls itself `agent-a` from `agent-a`.
- The `COMPARISON.md` files sealed inside each bundle were rendered before the wording changed and show the holds column as `0 / 0 (no edit was held)`. Read it as N/A. The combined `evals/milestone/COMPARISON.md` (rewritten by `milestone all`) says N/A.
