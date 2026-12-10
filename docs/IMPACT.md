# Impact of a change

```text
python -m blackbox impact ledger.money.round_money --store stores/demo-flight.rl      # symbol; --json for machines
python -m blackbox impact ledger/lineitem.py                                           # every symbol of a file
python -m blackbox impact "round half even" --text --pick 1                            # wording -> candidate symbols -> traversal
python -m blackbox impact ledger.tax.tax_amount --repo . --subdir demo-target --reviewers
```

Also one read-only MCP tool (`impact`) and a browser evidence view ([impact.html](../viewer/impact.html), precomputed from the demo target with measured coverage).

It returns, for a Python symbol: **transitive callers** with hop counts and the exact path and how each edge was resolved; the **public APIs** reached (public names that nothing else in the project
calls, or that the package re-exports); **tests ranked** by nearness with the reason for each (`measured coverage` from the guard recording, or `static reference`); files that **co-change** in Git with no
call or import path to the target, labelled `history only`; the history window and supporting commit count; optional reviewers from local Git history scoped to the affected files; and the **gaps**:
unresolved call sites, callers with no test evidence, no coverage, no Git index. An unsupported language or an unresolved symbol returns an honest empty answer with the reason (exit code 3).
An empty `tests` list is "none found", never "safe".

Co-change is a statistic about the past. It is never listed as a dependency, and it is not mixed into `callers`.

## Resolution (`astgraph.build_code_graph(..., improved=True)`)

The guard recording was built with the baseline rules and is unchanged (52 edges, 13 unresolved on the demo target; a test pins it). The impact analysis adds relative imports, re-exports through `__init__`,
inherited methods, `super()`, override candidates (only for classes the receiver can be an instance of, so an inherited fallback stays valid when a sibling override changes), and property reads.
`tests/test_impact.py::test_improved_resolution_resolves_what_the_baseline_cannot` shows each on a hand-built package where the baseline cannot resolve them.

## History index (`blackbox/history.py`)

Commits and the files each touched, in a Relate store. Ingest is incremental and one transaction: a failure halfway leaves the store as it was; ingesting twice adds nothing; renames are followed;
deletions drop the file from "current"; a branch change (the indexed tip is no longer an ancestor) rebuilds. Tests assert that the incremental index equals a clean rebuild at the same revision
after each of those.

## Not done

Reviewer suggestions use commit counts only. Languages other than Python are reported unsupported. The local text search is word overlap, not a model.
