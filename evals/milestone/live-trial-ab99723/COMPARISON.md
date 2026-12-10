# Guard-off versus guard-on: one comparison

Candidate `ab997239863d`. Claude Code 2.1.332 (Claude Code), model `sonnet`, effort `low`, two sessions per condition. Named test: `tests/test_export.py::test_export_csv_row_has_three_columns`. two sessions per condition started at the same moment; START BARRIER: the gateway accepts no edit until both sessions have read a file (identical in both conditions); same prompts, model, effort, budget and test command; guard-on additionally exposes check_edit, claim_files, release_claim, renew_claim, claims_status.

| condition | guard action | A landed | B landed | named test on base / A / B / A+B | landed tree: named test | requested changes present in the landed tree (A / B) | named-test outcome | holds (needed / unnecessary) |
|---|---|---|---|---|---|---|---|---|
| guard-off | none (guard tools not exposed) | yes: ledger/money.py | yes: ledger/money.py, ledger/export.py | pass / pass / pass / None | pass | ABSENT / present (lost: A) | **merge conflict** | 0 / 0 (no edit was held) |
| guard-on | agent-b check_edit: allow; agent-b check_edit: allow; agent-a check_edit: allow; agent-a claim: granted; agent-b claim: held | yes: ledger/money.py | no | pass / pass / pass / pass | pass | present / ABSENT | **no interaction (passes everywhere)** | 0 / 0 (no edit was held); 1 claim held (agent-b), no patch was proposed, so needed/unnecessary is untestable in this run |

## Separate lines (never counted as a merge-induced regression)

- **guard-off**: pre-existing failures none; individual-agent failures A none, B none; merge conflicts 1; other tests that pass on base, A and B but fail on A+B: none; sessions that changed nothing: none; landed tree equals the hypothetical A+B: False.
- **guard-on**: pre-existing failures none; individual-agent failures A none, B none; merge conflicts 0; other tests that pass on base, A and B but fail on A+B: none; sessions that changed nothing: ['agent-b']; landed tree equals the hypothetical A+B: True.
