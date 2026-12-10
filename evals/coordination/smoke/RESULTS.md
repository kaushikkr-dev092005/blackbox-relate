# Pre-edit coordination: results

Co-change learned from the first 80% of each history; pairs from the later 20%. Same candidate pairs for every policy. Historical co-change measures coupling, **not breakage**: whether the pairs would have broken each other was not measured (see Not measured).

## smoke (python, synthetic, pinned 99c3f46aa0)

29 source-touching commits (23 train, 6 evaluation); 8 source files at the pin; 4 positive and 4 negative pairs; future commits found in the model: 0. Co-change pairs learned: 28 (3 over the thresholds).

| policy | recall (flagged / positives) | false positives (flagged / negatives) | advisory rate | not judged |
|---|---|---|---|---|
| same-file | 0.0 (0/4) | 0.0 (0/4) | 0.0 | 0 |
| same-directory | 1.0 (4/4) | 1.0 (4/4) | 1.0 | 0 |
| graph-only | 0.25 (1/4) | 0.0 (0/4) | 0.125 | 0 |
| co-change-only | 0.75 (3/4) | 0.0 (0/4) | 0.375 | 0 |
| combined | 0.75 (3/4) | 0.0 (0/4) | 0.375 | 0 |

Decision latency of the combined policy (`claims.decide`, 8 calls): p50 0.0087 ms, p95 0.0116 ms, max 0.0133 ms. Hold rate: 0 by construction, because a hold needs the same path and every pair here has two different files.
Exclusions: {"task_commits": 6, "pairs_with_a_file_missing_at_the_pinned_revision": 0, "files_active_in_the_window": 7}

> Where the simpler policy wins: `same-directory` has higher recall than `combined` here (1.0 vs 0.75), at 1.0 false positives against 0.0.

## Notes

- Static edges (imports and calls) are read from the source at the PINNED revision. They are not learned from history, but they can include code written during the evaluation window, which the co-change model never saw.
- Candidate pairs are co-changed files, so every positive is a pair that really belonged to one task; a pair that was independent but changed in the same commit (a drive-by edit) counts as a positive.

## Not measured

- **Breakage** (branch-alone, combined, base test runs in disposable checkouts) was not run. It needs each repository's dependencies and test suite per pair and was not attempted.
- A policy that never flags anything also has zero false positives; read recall and false positives together.
