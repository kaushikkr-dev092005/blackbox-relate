# Affected-test retrieval: results

Subject: demo-target (the guard demo's invoicing library), offline smoke tier. Eligible functions (at least one test executes them in the oracle): **41**; candidate tests: 40; matched budget k = 10.
Oracle: measured per-test coverage in stores/demo-flight.rl (COVERS), read only by the oracle code path. Predictors never see it (guarded). `vector` is a lexical feature-hashing model, not a neural embedding.

| predictor @ budget | micro precision | micro recall | macro precision | macro recall | empty predictions | held-out misses | mean result size |
|---|---:|---:|---:|---:|---:|---:|---:|
| static-relate @ top-k | 0.995 | 0.781 | 0.973 | 0.907 | 1 | 54 | 4.73 |
| static-relate @ natural | 0.991 | 0.931 | 0.971 | 0.949 | 1 | 17 | 5.66 |
| grep @ top-k | 1.0 | 0.19 | 0.78 | 0.44 | 9 | 200 | 1.15 |
| grep @ natural | 1.0 | 0.19 | 0.78 | 0.44 | 9 | 200 | 1.15 |
| vector (lexical hashing fallback) @ top-k | 0.326 | 0.19 | 0.27 | 0.291 | 11 | 200 | 3.51 |
| vector (lexical hashing fallback) @ natural | 0.323 | 0.202 | 0.268 | 0.296 | 11 | 197 | 3.78 |

Oracle size per function (tests that execute it): mean 6.0, median 6, max 29. A budget of k = 10 cannot reach full recall on a function with a larger oracle.

Runtime over all functions (seconds): {"static-relate": 0.002, "grep": 0.005, "vector (lexical hashing fallback)": 0.047}.
Per-function best F1 at k = 10: {"static-relate": 26, "grep": 0, "vector (lexical hashing fallback)": 0, "ties": 15} (a tie means two or more predictors scored the same).

## Notes

- Smoke tier only: a small, offline cohort that CI runs in seconds. It is not the HTTPX benchmark.
