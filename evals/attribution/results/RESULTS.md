# Lost-change attribution: results

43 labelled writes. Labels frozen by hash before any result (evals/attribution/FROZEN.json). The independent oracle (pytest on the file state after each write) agrees with the hand label on 23 of 23 checked writes.

## ALL (n = 43 writes)

| method | TP | false accusations (FP) | missed loss (FN) | verified negatives (TN) | abstained on a real loss | abstained on no-loss | correct abstentions | unsupported verdicts | abstention rate | errors |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| blackbox | 13 | 2 | 1 | 19 | 0 | 0 | 8 | 0 | 0.186 | 3 |
| stale-order | 14 | 8 | 0 | 13 | 0 | 0 | 5 | 3 | 0.116 | 11 |
| chronological | 14 | 15 | 0 | 6 | 0 | 0 | 0 | 8 | 0.0 | 23 |

## fixture-capture (scripted sessions; not a real model session) (n = 6 writes)

| method | TP | false accusations (FP) | missed loss (FN) | verified negatives (TN) | abstained on a real loss | abstained on no-loss | correct abstentions | unsupported verdicts | abstention rate | errors |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| blackbox | 1 | 0 | 0 | 3 | 0 | 0 | 2 | 0 | 0.333 | 0 |
| stale-order | 1 | 1 | 0 | 2 | 0 | 0 | 2 | 0 | 0.333 | 1 |
| chronological | 1 | 1 | 0 | 2 | 0 | 0 | 0 | 2 | 0.0 | 3 |

## synthetic (n = 34 writes)

| method | TP | false accusations (FP) | missed loss (FN) | verified negatives (TN) | abstained on a real loss | abstained on no-loss | correct abstentions | unsupported verdicts | abstention rate | errors |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| blackbox | 12 | 0 | 0 | 16 | 0 | 0 | 6 | 0 | 0.176 | 0 |
| stale-order | 12 | 5 | 0 | 11 | 0 | 0 | 3 | 3 | 0.088 | 8 |
| chronological | 12 | 12 | 0 | 4 | 0 | 0 | 0 | 6 | 0.0 | 18 |

## synthetic-hard (n = 3 writes)

| method | TP | false accusations (FP) | missed loss (FN) | verified negatives (TN) | abstained on a real loss | abstained on no-loss | correct abstentions | unsupported verdicts | abstention rate | errors |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| blackbox | 0 | 2 | 1 | 0 | 0 | 0 | 0 | 0 | 0.0 | 3 |
| stale-order | 1 | 2 | 0 | 0 | 0 | 0 | 0 | 0 | 0.0 | 2 |
| chronological | 1 | 2 | 0 | 0 | 0 | 0 | 0 | 0 | 0.0 | 2 |

## Real captures

0 writes. No live Kiro CLI, Claude Code or Codex session has been recorded through the instrumented tool yet, so this group is empty. The scripted fixture above is not a substitute and is reported separately.

## Cases where a simpler method ties or wins

- All three methods find the loss in 13 writes: on an outdated read that really dropped the change, the simple order rule is as good.
- `hard-moved-section` write #4 (label lost): blackbox said no-loss, but a simpler method got it right.

## Errors of the blackbox method, side by side with its correct abstentions

| case | write | label | blackbox | stale-order | chronological |
|---|---:|---|---|---|---|
| missing-base | 4 | unknown | abstain (correct abstention) | abstain | loss |
| missing-read | 4 | unknown | abstain (correct abstention) | abstain | loss |
| missing-both | 4 | unknown | abstain (correct abstention) | abstain | loss |
| ambiguous-repeated-1 | 4 | ambiguous | abstain (correct abstention) | loss | loss |
| ambiguous-repeated-2 | 4 | ambiguous | abstain (correct abstention) | loss | loss |
| ambiguous-repeated-3 | 4 | ambiguous | abstain (correct abstention) | loss | loss |
| hard-reformatted | 4 | preserved | loss (ERROR) | loss | loss |
| hard-requoted | 4 | preserved | loss (ERROR) | loss | loss |
| hard-moved-section | 4 | lost | no-loss (ERROR) | loss | loss |
| fixture-capture | 9 | unknown | abstain (correct abstention) | abstain | loss |
| fixture-capture | 11 | unknown | abstain (correct abstention) | abstain | loss |
