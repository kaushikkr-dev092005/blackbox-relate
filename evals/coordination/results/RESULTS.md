# Pre-edit coordination: results

Co-change learned from the first 80% of each history; pairs from the later 20%. Same candidate pairs for every policy. Historical co-change measures coupling, **not breakage**: whether the pairs would have broken each other was not measured (see Not measured).

## flask (python, BSD-3-Clause, pinned 49943b5a94)

2016 source-touching commits (1612 train, 404 evaluation); 83 source files at the pin; 300 positive and 300 negative pairs; future commits found in the model: 0. Co-change pairs learned: 1460 (210 over the thresholds).

| policy | recall (flagged / positives) | false positives (flagged / negatives) | advisory rate | not judged |
|---|---|---|---|---|
| same-file | 0.0 (0/300) | 0.0 (0/300) | 0.0 | 0 |
| same-directory | 0.333 (100/300) | 0.133 (40/300) | 0.233 | 0 |
| graph-only | 0.273 (82/300) | 0.0 (0/300) | 0.137 | 0 |
| co-change-only | 0.367 (110/300) | 0.1 (30/300) | 0.233 | 0 |
| combined | 0.513 (154/300) | 0.107 (32/300) | 0.31 | 0 |

Decision latency of the combined policy (`claims.decide`, 600 calls): p50 0.212 ms, p95 0.5763 ms, max 1.1609 ms. Hold rate: 0 by construction, because a hold needs the same path and every pair here has two different files.
Exclusions: {"task_commits": 178, "pairs_with_a_file_missing_at_the_pinned_revision": 9, "files_active_in_the_window": 62}

## requests (python, Apache-2.0, pinned 76dfda3dbb)

2803 source-touching commits (2242 train, 561 evaluation); 37 source files at the pin; 128 positive and 109 negative pairs; future commits found in the model: 0. Co-change pairs learned: 1102 (310 over the thresholds).

| policy | recall (flagged / positives) | false positives (flagged / negatives) | advisory rate | not judged |
|---|---|---|---|---|
| same-file | 0.0 (0/128) | 0.0 (0/109) | 0.0 | 0 |
| same-directory | 0.617 (79/128) | 0.239 (26/109) | 0.443 | 0 |
| graph-only | 0.492 (63/128) | 0.0 (0/109) | 0.266 | 0 |
| co-change-only | 0.406 (52/128) | 0.0 (0/109) | 0.219 | 0 |
| combined | 0.766 (98/128) | 0.046 (5/109) | 0.435 | 0 |

Decision latency of the combined policy (`claims.decide`, 237 calls): p50 0.117 ms, p95 0.3992 ms, max 0.6178 ms. Hold rate: 0 by construction, because a hold needs the same path and every pair here has two different files.
Exclusions: {"task_commits": 152, "pairs_with_a_file_missing_at_the_pinned_revision": 34, "files_active_in_the_window": 35}

## relate (other, see the repository (Apache-2.0 per the published relate-wasm package), pinned 437e1e23be)

1229 source-touching commits (983 train, 246 evaluation); 3264 source files at the pin; 300 positive and 300 negative pairs; future commits found in the model: 0. Co-change pairs learned: 35481 (4158 over the thresholds).

> graph-only is not available: the other sources are not indexed by the Python call-graph builder, so the combined policy here is co-change only

| policy | recall (flagged / positives) | false positives (flagged / negatives) | advisory rate | not judged |
|---|---|---|---|---|
| same-file | 0.0 (0/300) | 0.0 (0/300) | 0.0 | 0 |
| same-directory | 0.24 (72/300) | 0.027 (8/300) | 0.133 | 0 |
| graph-only | n/a | n/a | None | 600 |
| co-change-only | 0.167 (50/300) | 0.01 (3/300) | 0.088 | 0 |
| combined | 0.167 (50/300) | 0.01 (3/300) | 0.088 | 0 |

Decision latency of the combined policy (`claims.decide`, 600 calls): p50 2.0679 ms, p95 24.9252 ms, max 80.4692 ms. Hold rate: 0 by construction, because a hold needs the same path and every pair here has two different files.
Exclusions: {"task_commits": 152, "pairs_with_a_file_missing_at_the_pinned_revision": 18, "files_active_in_the_window": 1547}

> Where the simpler policy wins: `same-directory` has higher recall than `combined` here (0.24 vs 0.167), at 0.027 false positives against 0.01.

## got (typescript, MIT, pinned 089c757a62)

1112 source-touching commits (889 train, 223 evaluation); 183 source files at the pin; 300 positive and 300 negative pairs; future commits found in the model: 0. Co-change pairs learned: 2098 (361 over the thresholds).

> graph-only is not available: the typescript sources are not indexed by the Python call-graph builder, so the combined policy here is co-change only

| policy | recall (flagged / positives) | false positives (flagged / negatives) | advisory rate | not judged |
|---|---|---|---|---|
| same-file | 0.0 (0/300) | 0.0 (0/300) | 0.0 | 0 |
| same-directory | 0.373 (112/300) | 0.29 (87/300) | 0.332 | 0 |
| graph-only | n/a | n/a | None | 600 |
| co-change-only | 0.3 (90/300) | 0.007 (2/300) | 0.153 | 0 |
| combined | 0.3 (90/300) | 0.007 (2/300) | 0.153 | 0 |

Decision latency of the combined policy (`claims.decide`, 600 calls): p50 0.0285 ms, p95 0.4559 ms, max 1.2558 ms. Hold rate: 0 by construction, because a hold needs the same path and every pair here has two different files.
Exclusions: {"task_commits": 189, "pairs_with_a_file_missing_at_the_pinned_revision": 86, "files_active_in_the_window": 179}

> Where the simpler policy wins: `same-directory` has higher recall than `combined` here (0.373 vs 0.3), at 0.29 false positives against 0.007.

## Notes

- Static edges (imports and calls) are read from the source at the PINNED revision. They are not learned from history, but they can include code written during the evaluation window, which the co-change model never saw.
- Candidate pairs are co-changed files, so every positive is a pair that really belonged to one task; a pair that was independent but changed in the same commit (a drive-by edit) counts as a positive.

## Not measured

- **Breakage** (branch-alone, combined, base test runs in disposable checkouts) was not run. It needs each repository's dependencies and test suite per pair and was not attempted.
- A policy that never flags anything also has zero false positives; read recall and false positives together.
