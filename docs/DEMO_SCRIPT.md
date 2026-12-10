# Judge walkthrough: narration and shot list (82 seconds)

**Status: the owner's own video is the one attached to the submission.** This file is the script for a short captioned walkthrough of the verified build. A captioned 82-second video was made from this script for the owner to review: each shot is a screenshot of the built incident page in Chromium, captions burned in, held for the shot's duration (no voice, no motion between shots). It is not stored in this repository. A narrated screen recording can be made from the same script.

Everything on screen comes from the committed store through the incident page (`viewer/incident.html`, built with `python scripts/build_site.py`). Every number is checked against `stores/trace.rl` by the release check; see [MILESTONE.md](MILESTONE.md) for the live-agent result in the last shot.

**Set-up.** `python scripts/build_site.py site` then `python -m http.server 8000 --directory site`, open `http://127.0.0.1:8000/incident.html` in Chrome at 1280 x 720, zoom 100%, no extensions. Captions are 30 px, white on dark, bottom third.

| Time | Shot | Caption (on screen) | Narration |
|---|---|---|---|
| 0:00 to 0:08 | Incident page just loaded: the question heading and the failing-test card | **Five tests failed. How many did Ada's overwrite actually break?** | "Five tests failed. How many did Ada's overwrite actually break?" |
| 0:08 to 0:22 | Click **Refresh Ada's read**. The panel shows `4 of 42 fail` and the outcome line `fail -> pass` for `test_negative_unit_price_is_rejected` | **Refresh Ada's read: 5 of 42 fail becomes 4 of 42.** Then: **The test that recovers: test_negative_unit_price_is_rejected** | "Replay the recorded run with one change: Ada reads the file again just before she edits. Five failures become four of forty-two. The one test that recovers is test_negative_unit_price_is_rejected. Her overwrite broke one test, not five." |
| 0:22 to 0:32 | Scroll the panel to the four names under **Still failing** | **Four failures remain (payments and report tests): not Ada's overwrite** | "Four failures remain. Those were never her overwrite." |
| 0:32 to 0:42 | Click **Correct Cy's helper call**. Panel shows `1 of 42 fail` | **Correct Cy's helper call: 1 of 42 fail** | "Correct Cy's invented helper call instead, and those four clear. One test still fails." |
| 0:42 to 0:50 | Click **Apply both corrections**. Panel shows `0 of 42 fail` | **Both corrections: 0 of 42 fail** | "Apply both, and all forty-two tests pass." |
| 0:50 to 1:02 | Scroll to **Controls**: *Preserved change* beside *Real loss* | **Same stale read. Bytes kept: 1 STALE_READ, 0 CLOBBERED. Bytes lost: 1 CLOBBERED.** | "Can the verdict be trusted? A stale read is about order; a lost update is about content. Same old read, but this write kept the other agent's change: one stale-read edge and no clobbered edge. The true loss gets one clobbered edge." |
| 1:02 to 1:22 | Full-screen card, text only, labelled *live trial, six-test project, bundle live-trial-ab99723* | **Live trial, four real Claude Code sessions, a six-test project.** Guard off: B erased A's change, all 6 tests passed. Guard on: Blackbox held B's claim, A's change survived, all 6 tests passed. **B's task remained unfinished. Regression prevention: unproven.** | "A second, smaller result with four real Claude sessions on a six-test project. With the guard off, agent B erased A's change and all six tests still passed. With enforcement on, Blackbox held B's claim and A's change survived; all six tests passed, and B's task was left unfinished. Whether this prevents a regression is unproven." |

**Do not say:** that the agents in the incident replay are language models (they are scripted); that the live trial shows prevention (it does not: the off-arm proposals conflicted before the named test could run, and B proposed nothing in the on-arm); that any edit hold was necessary or unnecessary (zero edit holds: N/A); that the 6-test live trial and the 42-test replay are one experiment.

**If a take goes wrong.** `incident.html?choice=ada`, `?choice=cy` and `?choice=both` open each state directly.
