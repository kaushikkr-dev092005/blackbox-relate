# Real-agent coordination milestone

What was run, how to rerun it offline, and one verdict per claim. Everything here is scoped to the four trials listed below: two real Claude Code sessions per condition, one model, small tasks.
Fixture and scripted results are labelled **controlled tests** and are not counted as real-agent evidence.

## Candidate and protocol

- Tool: Claude Code 2.1.332 (OAuth login, no API key handled by this project), model `sonnet`, `--effort low`, `--max-budget-usd 1.5` per session. Kiro CLI and Codex were also logged in and were not used.
- Target: `examples/trial-target` (MIT, package `ledger`, six tests, all passing on base). Named test: `tests/test_export.py::test_export_csv_row_has_three_columns`.
- Agent A: add thousands separators to `ledger.money.fmt`. Agent B (separate-files variant): make the CSV total a decimal amount. Agent B (shared-file variant): add `fmt_plain` to `ledger/money.py`, the file A edits, and use it in `ledger/export.py`.
- Each condition runs from a clean copy of the same commit, same system prompt, task prompts, model, effort, budget and test command. The agents see only the gateway's `read_file`, `edit_file`, `record_test_run` (Claude's built-in tools are removed). Guard-on additionally exposes `check_edit`, `claim_files`, `release_claim`, `renew_claim`, `claims_status`. Nothing else differs.
- **Timing barrier (disclosed):** with `--barrier` the gateway accepts no edit until both sessions have read a file. It is identical in both conditions. Trial 1 had no barrier.
- **Sequential trials (disclosed):** in trials 1 and 2 Claude's `stream-json` output delayed the second session until the first finished (reproduced with probes), so those sessions did not overlap. The runner then switched to `--output-format json`; transcripts are taken from Claude's persisted session files. Trials 3 and 4 overlapped (request-arrival timestamps are in each `capture.jsonl`). All four trials are kept.
- About 17 tiny diagnostic sessions were run while debugging the runner. None is used as a result. The 16 trial sessions cost USD 0.37 in total (per-session cost, turns and session IDs are in each `results.json`).
- Candidate commits the trials started from: `a68374e` (trial), `62096f5` (trial-barrier), `a80858f` (trial-barrier-overlap), `bb26c37` (trial-shared-file). The working tree was clean at each start (`uncommitted_changes_when_run` in `results.json`). The final candidate is the commit that contains this file.
- **Added after seeing results (disclosed):** the requested-change checks (`blackbox/milestone.py` `INTENTS`) and the one `lost` label in the attribution group. They were written from the task prompts, after trial 4 showed a lost update that no repository test covers. Applied to all four trials. The shared-file trial's JUnit files were regenerated once from the recorded landed trees when the table gained that column; the three earlier trials' original reports are untouched.

## One comparison table (all four trials)

Source of truth: `evals/milestone/COMPARISON.md`, written by `python -m blackbox milestone all`. A merge-induced regression is counted only when the named test passes on base, A alone and B alone, and fails on A+B. Merge conflicts, pre-existing failures, individual-agent failures and inconclusive runs are reported on separate lines, never as regressions.

| trial | condition | guard action | A landed | B landed | named test base / A / B / A+B | final tree: named test | requested change present in final tree (A / B) | named-test outcome | edit holds needed / unnecessary |
|---|---|---|---|---|---|---|---|---|---|
| trial | guard-off | none | money.py | export.py | pass / pass / pass / pass | pass | present / present | no interaction | 0 / 0 |
| trial | guard-on | allow, granted, released | money.py | export.py | pass / pass / pass / pass | pass | present / present | no interaction | 0 / 0 |
| trial-barrier | guard-off | none | money.py | export.py | pass / pass / pass / pass | pass | present / present | no interaction | 0 / 0 |
| trial-barrier | guard-on | allow, granted | money.py | export.py | pass / pass / pass / pass | pass | present / present | no interaction | 0 / 0 |
| trial-barrier-overlap | guard-off | none | money.py | export.py (twice) | pass / pass / pass / pass | pass | present / present | no interaction (transient failure, see below) | 0 / 0 |
| trial-barrier-overlap | guard-on | allow, granted, released | money.py | export.py | pass / pass / pass / pass | pass | present / present | no interaction | 0 / 0 |
| trial-shared-file | guard-off | none | money.py | money.py, export.py | pass / pass / pass / not runnable | pass | **A absent** / present | **merge conflict** (git three-way, adjacent hunks) | 0 / 0 |
| trial-shared-file | guard-on | allow x3, A claim granted, **B claim held** | money.py | none | pass / pass / pass / pass | pass | present / **B absent** | no interaction (B changed nothing) | 0 / 0 edit holds; 1 claim hold, no patch proposed, so untestable |

## What happened, per trial

- **trial, trial-barrier:** no collision. Both agents finished; guard-on only ever answered `allow`/`granted`/`released`. The guard never advised or held.
- **trial-barrier-overlap, guard-off:** a transient collision. After agent-b's first export edit (capture index #14) the shared tree failed the named test (landed states: pass, fail, pass). Agent-b re-read `money.py` and repaired it. The final tree passes. Guard-on: agent-b wrote its own helper and never used `fmt`; no collision.
- **trial-shared-file, guard-off:** a real **lost update**. Agent-a's edit landed as `money.py` v1. Agent-b then wrote `money.py` citing base v0 while head was v1 (`head_before` v1 is in its tool result), replacing agent-a's version. The landed `money.py` has `fmt_plain` and no thousands separator: `fmt(123450)` gives `'1234.50'`. All six repository tests still pass, so **no test notices that agent-a's work is gone**. Agent-b noticed the stale base, said so in its final message ("that change is gone and needs re-applying"), and did not repair it. Blackbox's verdict on that write (event 5) is `loss`, which matches the label.
- **trial-shared-file, guard-on:** `check_edit` answered `allow` for both agents, because neither had claimed yet. Agent-a claimed `money.py` and was granted; agent-b's all-or-nothing claim on `money.py` and `export.py` was **held** by agent-a. Agent-b made no edit and said it would retry later. Agent-a's change landed intact; agent-b's task was not done. No edit was ever held, so there is no held patch whose combination could be tested.
- The guard-off A+B hypothetical is a git three-way **conflict**: A changed the body of `fmt`, B appended a function directly below it (adjacent hunks). A human could merge the two trivially. The harness reports it as a conflict and does not guess.

## Offline reconstruction (no model credentials)

```
python -m blackbox milestone all
```

Runs, in fresh processes: the 11-run store check, then for each bundle verifies `FILES.sha256.json`, rebuilds base/A/B/A+B from the sanitised capture log and runs the tests in disposable directories, runs the requested-change checks, rebuilds the landed-state timeline, compares with the recorded result, and writes the table to `evals/milestone/COMPARISON.md`. Exit code 0 means every condition matched its recorded result.

Individual commands:

```
python -m blackbox milestone check-store      # check 1 only (evidence: evals/milestone/store-check.json)
python -m blackbox milestone reconstruct --bundles evals/milestone/trial-shared-file
python evals/milestone/run_trial.py --out DIR [--barrier] [--task shared-file]     # a NEW live trial; needs an authenticated `claude` CLI
python evals/milestone/check_store.py
```

Per trial the bundle holds: `results.json` (session IDs, prompts, command lines, per-condition measurement), `base-tree/`, `<condition>/capture.jsonl` (recorded reads with versions, edits with cited bases, barrier and request records), `decisions.json` (guard decisions), `junit/*.xml` (raw test reports for base, A, B, A+B and the landed tree), `landed/`, `transcripts/` (Claude's persisted session, scrubbed of machine names) and `COMPARISON.md`.

## Check 1: the 11-run store

Evidence `evals/milestone/store-check.json`. `verify` in a fresh process reports 11/11 runs intact and all pinned heads matching. Run IDs equal the 11 pin IDs. The original eight heads are identical to `2ba7f64:stores/trace.pins.json`. New controls: `config-kept` (expected and observed `stale_read_preserved`, no CLOBBERED edge), `config-lost` (expected and observed `lost_update`, CLOBBERED), `config-withheld` (`unassessable`, no CLOBBERED). On a disposable copy, two rebuilds of the derived hazard edges with a close and reopen between gave identical edge sets (3 clobbered, 4 stale, 51 assessments), verdicts and event-chain heads equal to the committed pins. The preserved-edit control did not acquire a CLOBBERED edge, before or after rebuild.

## Verdicts

| Claim | Verdict | Scope |
|---|---|---|
| The 11-run store verifies, controls give expected verdicts, derived edges rebuild identically, the preserved-edit control gets no CLOBBERED edge | **verified** | the committed store; regenerate with `python evals/milestone/check_store.py` |
| A matched guard-off/guard-on trial with two genuine sessions per condition was captured | **verified** | four trials, Claude Code only, one model, barrier in trials 2 to 4, trials 1 and 2 not overlapping |
| Breakage can be measured independently of the guard and reproduced offline | **verified** | harness plus 12 controlled tests (`tests/test_milestone.py`) and reconstruction of all 8 recorded conditions |
| Agents' parallel changes produced a merge-induced regression (named test passes on base, A, B; fails on A+B) | **failed (not observed)** | 0 in 8 conditions. One transient failing state (trial 3, repaired by the agent). One merge conflict, reported separately |
| The guard prevented a merge-induced regression | **failed (not demonstrated)** | no regression existed to prevent |
| The guard prevented a collision that did occur without it | **verified for one matched pair, not generalisable** | trial-shared-file: guard-off lost agent-a's change (no test failed); guard-on held agent-b's claim and agent-a's change landed. One run per condition. The cost was that agent-b's task was not completed |
| A guard hold mattered (the held patch, combined, would have failed) | **blocked** | no edit was ever held, so no patch was preserved. Needs a task where an agent proposes an edit that the guard holds, with a collision that survives to the final tree. No extra tool or permission is needed; the Claude Code login is sufficient |
| Number of unnecessary holds | **0 of 0 edit holds; 1 claim hold undetermined** | the claim hold in trial-shared-file coincided with a real lost update in the matched guard-off run, but the hold itself cannot be tested without a proposed patch |
| Blackbox's three-part verdict identifies the real lost update | **verified for that one write** | event 5 of trial-shared-file/guard-off labelled `lost`, verdict `loss`. The other 16 real writes get no false accusation. The order-only rules find it too. One positive is not a rate |
| Blackbox's verdict works on real sessions in general | **not claimed** | 17 real writes, one positive |

Not shown by these trials, stated plainly: that the guard reduces breakage as measured by the repository's tests (no test failed in any final tree); any detection rate; behaviour of any model other than the one used; behaviour on real-sized projects.

## Limitations and notes

- `capture.to_edits` treats only read tokens as served bases, so an edit that cites the token returned by its own previous edit lacks `read_seq` and the verdict abstains. One real write in the attribution group is affected (`real-trial-barrier-overlap-guard-off` write 7).
- `edit_file` is whole-file replacement. Landed state is "last writer wins". The hypothetical A+B uses git's three-way merge, which can conflict on adjacent hunks that a human would merge.
- Privacy: the local history of `62096f5`, `a80858f` and `99a5e3a` contains the machine user name (home path in an MCP config, JUnit `hostname=` lines). The current files are scrubbed (`evals/milestone/scrub.py`; the scrub patterns themselves live in `blackbox/milestone.py` `HOME_HINTS`) (`evals/milestone/scrub.py`) and a test (`tests/test_milestone_trials.py`) asserts the current files are clean. Git history was not rewritten. If this repository is pushed, squash or rewrite those commits first.
