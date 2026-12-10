# Pre-edit coordination (claims policy `claims-policy/1`)

Ask before you edit. `check_edit(session, path)` answers one of four decisions, each with the conflicting session, the path of up to two hops with the evidence for every hop,
the tests likely to be affected, and a next action. The decision and its explanation are the same object: `claims.explain` renders the fields the machine reads.

| Decision | When |
|---|---|
| `hold` | another session holds an active exclusive claim on **the same path** (a direct conflict) |
| `advise` | another session holds a claim within two hops of the path. Each hop is a **static** edge (an import or a call between files) or a **co-change** edge learned from Git history that passed the threshold (support ≥ 2 commits, confidence ≥ 0.5). `coupling` says `static`, or `probabilistic` as soon as one hop is history only |
| `insufficient` | no conflict can be seen, but the check cannot be trusted: the path or a claimed file is not in the index and other sessions hold claims |
| `allow` | no other session holds a claim within two hops and every claimed file is indexed |

Claims are exclusive, leased (default 300 s), scoped to a session, and carry a random token. Granting is all-or-nothing and idempotent per `request_id`. A unique constraint on
`ActiveClaim.id` (the path) means two exclusive grants of one path cannot both commit, even with two writers. A release or renewal must present the token of the claim that is
**active now**: a delayed release with an old token clears nothing. Expired claims are reaped by the next operation, so a disconnected session recovers without anyone calling it.
A claim stays active across related edits until it is released with reason `verified` or `handoff`.

Every call is a `Step` on the gateway's global `seq` (`claim`, `check_edit`, `release_claim`, `renew_claim`), and each decision is kept as a `ClaimDecision` node with the policy version and
the full payload. `python -m blackbox timeline --until N` shows the decisions and the claims that were active after step N; `claims_status(at_seq)` is the same rewind over MCP.

## Interfaces

| | |
|---|---|
| CLI | `python -m blackbox claims check --session bob --path ledger/money.py` (exit 3 = hold, 4 = insufficient evidence), `claims claim`, `claims release`, `claims status [--at N]` |
| MCP | `check_edit`, `claim_files`, `release_claim`, `renew_claim`, `claims_status` |
| Timeline | claim decisions and the active claims at any step |

## What it can and cannot enforce

Enforced: the gateway's `propose_edit` and `edit_file` refuse a path another session holds (`CLAIM_HELD`) before reading or writing anything; the working tree stays byte-identical (tested).
Advisory: `check_edit` and `claim_files` for any client that asks. **Not enforceable:** a client that writes files directly (an editor, `git`, a shell) never calls the gateway.
`claims_status` returns this statement with every answer.

## Measured

`python -m blackbox eval coordination` (see [EVALUATIONS.md](EVALUATIONS.md)): on Flask, 300 co-changed pairs from the last 20% of history, the combined policy flags 51.3% (154/300)
against 33.3% for same-directory and 27.3% for graph-only, at 10.7% false positives (32/300) against 13.3% for same-directory. On the non-Python repositories there is no graph, and
`same-directory` has the higher recall (Relate 24.0% vs 16.7%; got 37.3% vs 30.0%), at a far higher false-positive rate on got (29.0% vs 0.7%). Historical co-change measures coupling,
not breakage; breakage was not measured.

## Not done

The matched real-agent trials that were run (five bundles, two real Claude Code sessions per condition) are in [MILESTONE.md](MILESTONE.md). They are small: they show what the guard did in those trials and are not a rate of interventions, false alarms or missed collisions. In none of them did the guard hold an edit, so unnecessary edit holds are **N/A** (zero eligible edit holds). In the two shared-file trials one claim was held before any patch was proposed, which leaves its necessity untestable; regression prevention is unproven.
The missed and weakly supported cases are covered by tests: a co-change pair with support 1 is `allow` (a miss by design), and a path outside the index is `insufficient`, never `allow`.
