# Fork, taint, replay and diff

The counterfactual workflow: *what if this one decision had been different?* Every number on this page is produced by `tests/trace/test_phase3.py` against the committed `stores/trace.rl`, and each is reproduced by the commands shown.

## The workflow

```bash
python -m blackbox fork planted --at 20 --name fix-both                       # copy the run; events 1..20 become frozen history
python -m blackbox intervene fix-both --event step:ada.r_li --mark-wrong      # ada's stale read of lineitem.py
python -m blackbox intervene fix-both --event step:cy.plan  --mark-wrong      # cy's plan that calls a helper that does not exist
python -m blackbox taint  fix-both                                            # the descendant cone of both, by Cypher
python -m blackbox replay fix-both --executor scripted                        # re-execute ONLY the tainted events
python -m blackbox diff   planted fix-both-replay                             # what diverged
```

Each step is a graph operation. `fork` copies the run inside the store and adds `(fork)-[:FORKED_FROM {at_seq}]->(parent)`. `taint` runs one reachability query per intervention (`SHORTEST 1 (s)<-[:DERIVED_FROM]-+(d)`, see [QUERIES.md](QUERIES.md)) and marks the union. `replay` re-executes the tainted *steps* and reuses the recorded events of every other step. `diff` aligns the two runs on `ekey` (`<step>#<part>`) and compares payloads, versions and the last test run, in Cypher.

## What replay re-executes

An event is **tainted** if it is a descendant of an intervention in the `DERIVED_FROM` graph. Replay re-executes tainted events and reuses every other event **keyed by `payload_hash`**: the recorded event is kept only if recomputing its inputs gives the recorded `input_hash`. If an event the graph judged unaffected would have different inputs, replay raises `ReplayLeak`: the graph is missing a causal edge. So replay is also a **completeness test of the causal graph** (`test_replay_catches_a_missing_causal_edge` removes part of the cone on purpose and requires the leak).

Executors live in `blackbox/trace/replay.py`:

| Executor | What it does | Status |
|---|---|---|
| `recorded` | reuses every recorded output, re-executes nothing | control: re-executes 0 of 150 events and reproduces the original hash-chain head exactly |
| `scripted` | re-executes tainted steps with the scenario's deterministic decision functions and runs the **real** file operations and the **real `pytest`** | powers the deterministic demo |
| `live` | would call a language model for tainted steps | **not implemented, on purpose.** Model calls are not deterministic and this project records no model output. It raises `NotImplementedError` with that explanation. |

## Measured results

All on the planted run (150 events). "Re-executed" is the share of the 150 **recorded** events whose step was re-run; the same replay may also *insert* new events (a fresh read) and some recorded events *no longer occur* (the error event of a test run that now passes), and the three always add up: re-executed + reused + no longer occurring = 150.

| Intervention | Tainted | Re-executed | Reused | Inserted | No longer occur | Final test run |
|---|---|---|---|---|---|---|
| mark ada's stale read wrong | 18 of 150 | 18 (**12.0%**) | 132 | 3 | 0 | 4 failing (was 5): `test_negative_unit_price_is_rejected` **flips fail to pass** |
| mark cy's hallucinating plan wrong | 78 of 150 | 78 (**52.0%**) | 72 | 0 | 0 | 1 failing: the four `round_half_up_cents` failures are gone |
| both | 85 of 150 | 83 (**55.3%**) | 65 | 3 | 2 | **all green**: 5 tests flip fail to pass |

The percentage is a measurement of this scenario, not an estimate: the race fix touches only ada's later steps, whereas the hallucination sits upstream of cy's whole retry loop, ben's follow-on edit and every later test run (test runs depend on the whole workspace, see [CAUSALITY.md](CAUSALITY.md)).

### Verified against ground truth

Reuse is not trusted blindly. `test_incremental_replay_equals_full_re_execution` re-executes the **entire** scenario from scratch with the same interventions (no reuse at all) and requires the incremental replay to match it **event for event**: same keys, same payload hashes, same causal parents. It passes for all three interventions. Wall time (measured on the development machine, one run each): the race fix takes 1.2 s incrementally against 6.8 s for the full re-execution; the larger cones (52% and 55% of events, and `pytest` dominates the cost) take 5.7 to 5.8 s against 6.9 to 7.0 s. Times vary by machine; the event counts do not.

## Honest limits

- **The replay is deterministic because the agents are scripted.** A real LLM would produce a different message on re-execution; that is why `live` is unimplemented and why the *scripted* executor stands in for it. What this demonstrates is the machinery (taint cone, selective re-execution, reuse by hash, completeness check, diff), not the behaviour of any model.
- **"Mark wrong" needs a counterfactual.** For a step marked wrong, the scenario supplies the corrected decision (`alt`) or, for a read, the replay re-reads the file at the consumer's time. A step without a counterfactual refuses with a clear error; use `--set FIELD=VALUE` to override one of its arguments instead.
- **Taint is as good as the graph.** It is an upper bound built from declared and observed data flow ([CAUSALITY.md](CAUSALITY.md), limits 1 to 4).
- **One fork point per fork, interventions after it.** Events at or before `--at` are frozen; an intervention there is refused.
- **Forks of forks are not supported.** Fork the recorded run.
