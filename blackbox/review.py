"""Reviewer workflow: a local report of the incident, and the rule that decides whether a test result validates an edit.

`validates` is deliberately strict. A green test run does not validate an edit unless it is a run OF THAT EDIT (the same tree, not another commit's)
and it ran the tests that actually exercise the edited code. A passing unrelated test, a result from another commit, or an empty selection can never
turn an edit green. Missing evidence is `pending`, never a pass.

The report is written to a local file by default. Appending it to a CI job summary is opt-in (`--github-summary`) and only does anything inside GitHub Actions.
"""
from __future__ import annotations

import os
from pathlib import Path

from blackbox import impact
from blackbox.store import open_store
from blackbox.trace import hazards, incident

ROOT = Path(__file__).resolve().parents[1]


def validates(edit_tree: str, results: dict | None, required: list[str]) -> dict:
    """Does `results` (a test run: `{tree, tests: {nodeid: pass|fail}}`) validate an edit that produced `edit_tree`, given the tests that exercise it?"""
    if not results:
        return {"status": "pending", "reason": "no test run is recorded for this edit"}
    if results.get("tree") != edit_tree:
        return {"status": "pending", "reason": "the test run is for a different tree (another commit or a later edit); it says nothing about this edit"}
    if not required:
        return {"status": "pending", "reason": "no test is known to exercise this edit; an empty selection is not a pass"}
    tests = results.get("tests", {})
    absent = [t for t in required if t not in tests]
    if absent:
        return {"status": "pending", "reason": f"{len(absent)} test(s) that exercise this edit were not in the run: {', '.join(absent[:3])}", "absent": absent}
    failed = [t for t in required if tests[t] != "pass"]
    if failed:
        return {"status": "failed", "reason": f"{len(failed)} test(s) that exercise this edit fail: {', '.join(failed[:3])}", "failed": failed}
    return {"status": "validated", "reason": f"all {len(required)} test(s) that exercise this edit ran on this tree and passed"}


def final_run(conn, run: str) -> dict | None:
    rows = incident.rows(conn, "MATCH (e:Event {run: $r, kind: 'test_run'}) WITH e ORDER BY e.seq DESC LIMIT 1 RETURN e.seq AS seq, e.workspace AS tree, e.tests AS tests", r=run)
    if not rows:
        return None
    import json
    return {"seq": rows[0]["seq"], "tree": rows[0]["tree"], "tests": json.loads(rows[0]["tests"] or "{}")}


def incident_report(store: Path = ROOT / "stores" / "trace.rl", base_url: str = "https://kaushikkr-dev092005.github.io/blackbox-relate/viewer") -> str:
    conn = open_store(store, read_only=True)
    try:
        choices = {c["id"]: incident.summarise(conn, c) for c in incident.CHOICES}
        found = hazards.find(conn, incident.RUN)
        run_result = final_run(conn, incident.RUN)
        loss = incident.rows(conn, incident.LOSS_VERSIONS, run=incident.RUN)
        index = impact.Index(ROOT / "demo-target", "ledger")
    finally:
        conn.close()
    o = choices["original"]
    lines = ["# Incident review: which agent erased the fix?", "",
             f"Open the evidence: {base_url}/incident.html?choice=original (no sign-in; every number below is a result from the recording).", "",
             f"- Final test run of the recording: **{o['failures']} of {o['tests']} tests fail**."]
    for c in loss:
        lines.append(f"- Supported loss: **{c['writer']}'s edit #{c['write_seq']}** wrote `{c['path']}` from an outdated read and removed {c['other_agent']}'s change (#{c['lost_event']}); end state: **{c['end_state']}**.")
    lines += ["", "## What each recorded decision would have changed (precomputed replays stored in the recording)", "",
              "| choice | failures | tests that change | events re-executed / original | reused | removed | inserted |", "|---|---:|---|---|---:|---:|---:|"]
    for c in incident.CHOICES:
        s = choices[c["id"]]
        k = s.get("counts")
        flips = "<br>".join(f"`{f['test']}`: {f['before']} → {f['after']}" for f in s.get("flips", [])) or "none"
        lines.append(f"| {c['title']} | {s['failures']} of {s['tests']} | {flips} | " + (f"{k['rerun']} / {k['original']} ({100 * k['rerun'] / k['original']:.1f}%) | {k['reused']} | {k['removed']} | {k['inserted']} |" if k else "not a replay | | | |"))
    unk = [a for a in found["assessments"] if a["verdict"] == "unassessable"]
    lines += ["", "## Unknowns", "",
              f"{len(unk)} of {found['coverage']['writes']} edits in the recording could not be assessed, and are not the same as clean: "
              + ("; ".join(sorted({r for a in unk for r in a['reasons']})) or "none") + "."]
    suggested = index.impact("ledger/lineitem.py", use_coverage=False)["tests"]
    required = [f["test"] for f in choices["ada"].get("flips", [])]       # the tests whose outcome the replay without the loss changes: evidence, not a guess
    lines += ["", "## Tests that exercise the lost edit", "", "Required (their outcome changes in the replay where the edit is not lost):"] + [f"- `{t}`" for t in required]
    lines += ["", "Suggested by static analysis of the code the edit touches (not run here):"] + [f"- `{t['test']}`: {t['reasons'][0]}" for t in suggested[:5]]
    v = validates(run_result["tree"], {"tree": run_result["tree"], "tests": run_result["tests"]}, required)
    lines += ["", "## Is the edit validated?", "", f"**{v['status']}**: {v['reason']}", "",
              "A passing unrelated test, a result from another commit, or an empty test selection never validates an edit.", ""]
    return "\n".join(lines)


def write_report(out: Path, store: Path = ROOT / "stores" / "trace.rl", github_summary: bool = False) -> dict:
    text = incident_report(store)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8", newline="\n")
    appended = False
    if github_summary and os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as fh:
            fh.write(text + "\n")
        appended = True
    return {"written": str(out), "github_summary_appended": appended}
