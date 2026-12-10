# Affected-test retrieval: results

Subject: https://github.com/encode/httpx at e347fb5e93 (BSD-3-Clause). Eligible functions (at least one test executes them in the oracle): **413**; candidate tests: 539; matched budget k = 10.
Oracle: coverage.py per-line contexts (dynamic_context = test_function) over the full test run, mapped to functions. Predictors never see it (guarded). `vector` is a lexical feature-hashing model, not a neural embedding.

| predictor @ budget | micro precision | micro recall | macro precision | macro recall | empty predictions | held-out misses | mean result size |
|---|---:|---:|---:|---:|---:|---:|---:|
| static-relate @ top-k | 0.663 | 0.027 | 0.259 | 0.083 | 265 | 27262 | 2.76 |
| static-relate @ natural | 0.504 | 0.079 | 0.246 | 0.111 | 265 | 25803 | 10.65 |
| grep @ top-k | 0.454 | 0.018 | 0.22 | 0.156 | 239 | 27524 | 2.63 |
| grep @ natural | 0.339 | 0.046 | 0.214 | 0.192 | 239 | 26734 | 9.16 |
| vector (lexical hashing fallback) @ top-k | 0.226 | 0.029 | 0.212 | 0.129 | 4 | 27203 | 8.75 |
| vector (lexical hashing fallback) @ natural | 0.172 | 0.147 | 0.179 | 0.289 | 4 | 23897 | 58.09 |

Oracle size per function (tests that execute it): mean 67.8, median 16, max 415. A budget of k = 10 cannot reach full recall on a function with a larger oracle.

Runtime over all functions (seconds): {"static-relate": 0.044, "grep": 1.076, "vector (lexical hashing fallback)": 6.238}.
Per-function best F1 at k = 10: {"static-relate": 74, "grep": 81, "vector (lexical hashing fallback)": 118, "ties": 140} (a tie means two or more predictors scored the same).

## Notes

- The oracle is per-test line coverage of the pinned tests mapped to functions. A function with no executing test is not eligible, so the denominator is the number of functions the test suite actually exercises, not every function.
- Parametrised tests share one node id; async and fixture-driven tests are covered like any other function that coverage.py can attribute.
- A first full run (evals/retrieval/results-first-run) used a static test-reference resolver that did not follow re-exports through httpx/__init__.py: 397 of 413 static predictions were empty. The resolver was fixed for every Python package (and a weaker method-name rule was added, labelled as such) and the run repeated. The oracle and the candidate tests were not changed between runs. Both tables are published.
- The vector predictor is a lexical feature-hashing model (blackbox/embedding.py, frozen: tests/data/embedding_vectors.json pins its output). It is a fallback, not a neural embedding model.
