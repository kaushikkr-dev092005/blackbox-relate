# Addendum to `live-trial-ab99723`: the guard-off A+B report

The sealed bundle `../live-trial-ab99723/` is untouched. This folder adds an independent rerun next to it. Nothing here is listed in the bundle's `FILES.sha256.json`.

**What the A+B test run actually shows.** In the guard-off condition the two agents' proposals, applied one after the other to the base, do not merge: `ledger/money.py` gets a merge-conflict marker at line 14.
Python cannot import it, so pytest stopped at collection. Result: **3 tests, 3 collection errors, 0 failures, 0 passed**. The modules that failed to import are `tests/test_export.py`, `tests/test_invoice.py` and `tests/test_money.py`.
**The named test `tests/test_export.py::test_export_csv_row_has_three_columns` never ran.** The table therefore says "merge conflict", not "pass" and not "regression".

**Why there are two files.**

| | file | sha256 | well-formed XML |
|---|---|---|---|
| original, sealed, kept byte for byte | `../live-trial-ab99723/guard-off/junit/A_plus_B.xml` | `5758aa57f548cf9e4f29b52df03aa30ca032a8bb1b906ddb71fd936f1c91ca96` | **no** (`mismatched tag: line 25, column 33`: the privacy scrubber wrote the bare text `<home>` into a traceback) |
| independent rerun as Astra produced it (not published: it names the reviewer's machine and folders) | n/a | `42e761b5fb95cdcbe943c24afa857dc61d7324d1464a4ccd6094c5db8200fb35` | yes |
| independent rerun, published copy | `guard-off.A_plus_B.independent.xml` | `71ec32b6c0c9d7c69f61c21e77eae9d9a9910896e9af41fd7437864fb4120713` | yes |

The published copy differs from Astra's file only by removing the host name attribute and replacing the home folder and the reviewer's working folder with the text `<home>` and `<A+B tree>` (escaped, so the XML stays valid). No test result was changed.

**Origin of the rerun.** Revision `ab997239863d1d9c92a2cde04b2275a8d9f7d8d6`. Run by the independent reviewer (Astra) at 2026-12-10T16:08:33+05:30 with Python 3.12.10 and pytest 9.1.1, in a directory rebuilt from the bundle's recorded A+B patch. Command: `python -m pytest -q -p no:cacheprovider --junitxml <report.xml>`, exit code 2. Details in `ARTIFACTS.json`.

**Check it yourself.** `python -m blackbox milestone reconstruct --bundles evals/milestone/live-trial-ab99723` rebuilds A+B from the capture log in a temporary folder and reports the same thing (`A+B: None`, outcome `merge conflict`). The test `tests/test_milestone_trials.py::test_the_guard_off_ab_report_is_malformed_and_the_independent_rerun_is_valid` checks the hashes, the malformed original, the valid rerun, the three errors and the missing named test.

**Fixed at the source.** `blackbox/capture.py` `scrub_report` now escapes its placeholders, so a report written by a later trial is well-formed. The recorded files were not rewritten.
