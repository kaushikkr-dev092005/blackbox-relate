# Evaluations

Three evaluations, one command each. `--smoke` is the small offline tier that CI runs. Raw per-case JSON and CSV are written next to each table.

| | Command | Smoke (offline, seconds) | Full |
|---|---|---|---|
| Lost-change attribution | `python -m blackbox eval attribution` | the same run (it is already offline and takes 2 s) | the same |
| Pre-edit coordination | `python -m blackbox eval coordination [--smoke] [--workdir DIR]` | a synthetic repository | clones four pinned repositories (network, about 6 minutes) |
| Affected-test retrieval | `python -m blackbox eval retrieval [--smoke] [--workdir DIR]` | the demo target with the guard recording as the oracle | clones HTTPX at a pinned revision, installs it in a venv, runs its tests under per-test coverage (network, about 5 minutes) |

Nothing from another project's published results is copied into these tables.

## 1. Lost-change attribution ([results](../evals/attribution/results/RESULTS.md))

Ground truth: a hand label per write, written before any result was computed and frozen by hash (`evals/attribution/FROZEN.json`; the run refuses to start if `cases.json` changed),
cross-checked by an independent oracle (pytest on the file state after the write: 23 of 23 agree). 43 labelled writes: 34 synthetic, 3 synthetic-hard, 6 from the scripted capture fixture.
**Real captures** are a separate group, not in the table below: 21 writes from the real Claude Code trials in [MILESTONE.md](MILESTONE.md), of which two (the same collision seen in two trials) lost another agent's change (labelled after the verdict was seen). Blackbox, the order rule and the flat log each find both and accuse nothing falsely. Two positives are not a detection rate. The ALL table in `evals/attribution/results/RESULTS.md` includes the group (n = 64).

| method | TP | false accusations | missed loss | verified negatives | correct abstentions | unsupported verdicts |
|---|---:|---:|---:|---:|---:|---:|
| blackbox (three-part verdict) | 13 | 2 | 1 | 19 | 8 | 0 |
| every stale write lost the edit | 14 | 8 | 0 | 13 | 5 | 3 |
| flat chronological log | 14 | 15 | 0 | 6 | 0 | 8 |

Read this honestly: the 30 ordinary cases were written alongside the method, and it scores perfectly on them. After seeing that, three **hard** cases it should get wrong were added and labelled the same
way: a change kept but reformatted (`workers = 4`), kept but requoted, and a line that survives under a different INI section. The content rule accuses twice falsely and misses the section move,
which the simple order rule catches. The cases are in the table, not removed.

## 2. Pre-edit coordination ([results](../evals/coordination/results/RESULTS.md))

Pinned (see `evals/coordination/repos.json`, fixed before the full run): Flask, Requests, Relate, got. Co-change is learned from the **first 80% of commits only** (a test asserts no later commit is in the
model; 0 found in every repository). Positives are pairs of files changed together by a task-sized (2 to 10 source files) commit in the last 20%; negatives are pairs active in that window that never
changed together, sampled with a fixed seed. All five policies are scored on the identical pairs. Per-repository recall, false positives with raw counts, advisory rate, latency (combined policy, p50
0.03 to 2.4 ms) and exclusions are in the results. Static graph coverage is Python only, so for Relate and got the combined policy is co-change only and says so.

**Not measured: breakage.** Historical co-change measures coupling. Running each repository's tests on branch-alone, combined and base checkouts was not attempted. `same-directory` beats the combined policy on recall for Relate and got; the table shows it.

## 3. Affected-test retrieval ([results](../evals/retrieval/results/RESULTS.md))

HTTPX at `e347fb5e93`, oracle = coverage.py per-line contexts over the full test run mapped to functions. **413 eligible functions** (functions at least one test executes), 539 candidate tests, budget k = 10.
Predictors never see the oracle (`guard_against_oracle` raises `Contamination` if COVERS edges reach one; a test proves it). The vector predictor is a **lexical feature-hashing fallback**, not a neural embedding model.

| predictor | micro precision @10 | micro recall @10 | micro precision (natural) | micro recall (natural) | empty predictions |
|---|---:|---:|---:|---:|---:|
| static Relate traversal | 0.663 | 0.027 | 0.504 | 0.079 | 265 |
| function-name grep | 0.454 | 0.018 | 0.339 | 0.046 | 239 |
| lexical vector | 0.226 | 0.029 | 0.172 | 0.147 | 4 |

The oracle is large (mean 67.8 tests per function, median 16, max 415) because any test that executes a line counts, so recall at k = 10 is bounded low for every predictor. Per-function best F1 at k = 10:
static 74, grep 81, vector 118, ties 140. **Static traversal has the best precision but is not the best retriever here**; it returns nothing for 265 of 413 functions.
A first full run, with a test-reference resolver that did not follow re-exports through `httpx/__init__.py`, returned nothing for 397 of 413; that run is published in `evals/retrieval/results-first-run/`, the resolver was fixed
for every Python package, and the run repeated with the oracle unchanged.
