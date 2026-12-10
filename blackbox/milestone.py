"""Breakage measured independently of the guard.

Given a capture log of two sessions, rebuild each session's own change from what it actually READ (not from what ended up in the shared tree), and run the same
tests on four disposable copies: the base, A alone, B alone, and A+B. The guard plays no part in these runs. Then, separately, the tree that actually landed.

    merge-induced regression   a named test PASSES on base, on A alone and on B alone, and FAILS on A+B

Everything else is reported on its own line and never counted as a merge-induced regression: a test that already fails on base (pre-existing), a test that
fails on one agent's change alone (an individual-agent failure), a three-way merge with conflicts, and a run that did not produce a usable report (inconclusive).

If the guard held an edit, the proposed patch was logged BEFORE the decision (`held_edit`). The hypothetical combination (the held patch applied as if it had
landed) is tested separately from what actually landed, so a hold is credited only when the test shows it mattered.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from blackbox import capture

SCENARIOS = ("base", "A", "B", "A+B")
def home_hints() -> list[str]:
    """Names of the machine that records trials (login name, home folder name, host name) plus BLACKBOX_SCRUB_HINTS (comma separated), found at run time.
    They are scrubbed from anything that is published. They are never written into the repository: a literal list here would itself be a leak."""
    import getpass
    import os
    import socket
    names = set(filter(None, os.environ.get("BLACKBOX_SCRUB_HINTS", "").split(",")))
    for get in (getpass.getuser, lambda: Path.home().name, socket.gethostname):
        try:
            names.add(get())
        except Exception:      # noqa: BLE001 - a missing login name must not stop a trial
            pass
    return sorted(n.strip() for n in names if len(n.strip()) >= 3)


HOME_HINTS = home_hints()


# ---------------------------------------------------------------------------------------------- patches from the capture log
def version_contents(log: list[dict]) -> dict[tuple[str, int], str]:
    out: dict[tuple[str, int], str] = {}
    for r in log:
        if r["kind"] == "snapshot":
            out[(r["path"], r["version"])] = r["content"]
        elif r["kind"] == "edit" and r.get("ok") and r.get("result"):
            out[(r["path"], r["result"]["version"])] = r["content"]
        elif r["kind"] == "untracked_change":
            out[(r["path"], r["after"]["version"])] = r["content"]
    return out


def session_changes(log: list[dict], session: str, include_held: bool = False) -> dict[str, dict]:
    """path -> {base_content, final_content, base_version, base_observed, edits}. The base is the version the session CITED for its first edit of the
    path (declared), else the version its last read of the path returned (recorded), else version 0 and `base_observed` False."""
    vc = version_contents(log)
    changes: dict[str, dict] = {}
    last_read: dict[str, int] = {}
    for r in log:
        if r["kind"] == "read" and r.get("ok") and r["session"] == session:
            last_read[r["path"]] = r["version"]
        is_edit = r["kind"] == "edit" and r.get("ok") and r["session"] == session
        is_held = include_held and r["kind"] == "held_edit" and r["session"] == session
        if not (is_edit or is_held):
            continue
        p = r["path"]
        if p not in changes:
            declared = r["base"]["version"] if r.get("base") and r["base"].get("version") is not None else None
            ver, observed = (declared, True) if declared is not None else (last_read[p], True) if p in last_read else (0, False)
            changes[p] = {"base_version": ver, "base_observed": observed, "base_content": vc.get((p, ver), vc.get((p, 0), "")), "final_content": r["content"], "edits": 0, "held": False}
        changes[p]["final_content"] = r["content"]
        changes[p]["edits"] += 1
        changes[p]["held"] = changes[p]["held"] or is_held
    return changes


def three_way(ours: str, base: str, theirs: str) -> tuple[str, int]:
    """git merge-file: apply the change base->theirs onto ours. Returns (text, number of conflicts)."""
    with tempfile.TemporaryDirectory(prefix="bbx-merge-") as tmp:
        t = Path(tmp)
        for n, s in (("ours", ours), ("base", base), ("theirs", theirs)):
            (t / n).write_text(s, encoding="utf-8", newline="\n")
        p = subprocess.run(["git", "merge-file", "-p", "ours", "base", "theirs"], cwd=t, capture_output=True, text=True, encoding="utf-8")
        if p.returncode < 0 or p.returncode > 127:
            raise RuntimeError(f"git merge-file failed: {p.stderr}")
        return p.stdout, p.returncode


def apply_changes(files: dict[str, str], changes: dict[str, dict]) -> tuple[dict[str, str], int]:
    out, conflicts = dict(files), 0
    for p, c in changes.items():
        merged, n = three_way(out.get(p, ""), c["base_content"], c["final_content"])
        out[p], conflicts = merged, conflicts + n
    return out, conflicts


def patch_text(before: dict[str, str], after: dict[str, str]) -> str:
    import difflib
    out = []
    for p in sorted(set(before) | set(after)):
        if before.get(p, "") != after.get(p, ""):
            out += list(difflib.unified_diff(before.get(p, "").splitlines(True), after.get(p, "").splitlines(True), f"a/{p}", f"b/{p}"))
    return "".join(out)


# ---------------------------------------------------------------------------------------------- running tests in disposable copies
def run_tests(files: dict[str, str], tests: dict[str, str], out_junit: Path | None = None, timeout: float = 120) -> dict:
    """Write `files` + `tests` into a fresh temp directory and run pytest there. Returns {results: {nodeid: pass|fail|skip}, returncode, usable}."""
    with tempfile.TemporaryDirectory(prefix="bbx-wt-") as tmp:
        t = Path(tmp)
        for p, s in {**tests, **files}.items():
            (t / p).parent.mkdir(parents=True, exist_ok=True)
            (t / p).write_text(s, encoding="utf-8", newline="\n")
        junit = t / "report.xml"
        try:
            proc = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", f"--junitxml={junit}", "tests"], cwd=t, capture_output=True, text=True, encoding="utf-8", timeout=timeout)
        except subprocess.TimeoutExpired:
            return {"results": {}, "returncode": None, "usable": False, "why": "timeout"}
        if not junit.exists():
            return {"results": {}, "returncode": proc.returncode, "usable": False, "why": "no report written: " + proc.stdout[-300:]}
        results = {k.replace("\\", "/"): v for k, v in capture.parse_junit(junit).items()}
        if out_junit:
            out_junit.parent.mkdir(parents=True, exist_ok=True)
            out_junit.write_text(capture.scrub_report(junit.read_text(encoding="utf-8"), HOME_HINTS), encoding="utf-8", newline="\n")
        return {"results": results, "returncode": proc.returncode, "usable": bool(results), "why": "" if results else "empty report", "output_tail": proc.stdout[-400:]}


# The requested change of each agent, as an executable check written from the task prompt (evals/milestone/run_trial.py TASKS). It is separate from the repository's tests on purpose:
# a lost update removes a behaviour that no existing test may cover, so the named test can pass while one agent's work is gone.
INTENTS = {"A": "from ledger.money import fmt\nassert fmt(123450) == '1,234.50'",
           "B": "from ledger.export import csv_row\nassert csv_row('x', 1, 123450) == 'x,1,1234.50'",
           "B-helper": "from ledger.money import fmt_plain\nassert fmt_plain(123450) == '1234.50'"}


def intents_present(files: dict[str, str], variant: str = "separate-files", timeout: float = 60) -> dict[str, bool]:
    """Is each agent's requested change present in this tree? {"A": bool, "B": bool}. B's check includes the helper in the shared-file variant."""
    need = {"A": ["A"], "B": ["B", "B-helper"] if variant == "shared-file" else ["B"]}
    with tempfile.TemporaryDirectory(prefix="bbx-intent-") as tmp:
        t = Path(tmp)
        for p, s in files.items():
            (t / p).parent.mkdir(parents=True, exist_ok=True)
            (t / p).write_text(s, encoding="utf-8", newline="\n")
        res = {}
        for who, names in need.items():
            ok = True
            for n in names:
                try:
                    ok = ok and subprocess.run([sys.executable, "-c", INTENTS[n]], cwd=t, capture_output=True, timeout=timeout).returncode == 0
                except subprocess.TimeoutExpired:
                    ok = False
            res[who] = ok
        return res

def classify(test: str, scen: dict[str, dict], conflicts: int) -> dict:
    """The verdict for ONE named test across base, A, B and A+B."""
    r = {k: (v["results"].get(test) if v.get("usable") else None) for k, v in scen.items()}
    if conflicts:      # the combination is not a program (conflict markers), so its test result says nothing about the interaction; reported on its own
        return {"test": test, "outcome": "merge conflict", "results": r, "conflicts": conflicts}
    unusable = [k for k, v in scen.items() if not v.get("usable")]
    if unusable or any(r[k] is None for k in SCENARIOS):
        return {"test": test, "outcome": "inconclusive", "why": f"no usable result for {', '.join(unusable) or ', '.join(k for k in SCENARIOS if r[k] is None)}", "results": r}
    if r["base"] != "pass":
        return {"test": test, "outcome": "pre-existing failure", "results": r}
    if r["A"] != "pass" or r["B"] != "pass":
        who = [k for k in ("A", "B") if r[k] != "pass"]
        return {"test": test, "outcome": "individual-agent failure", "who": who, "results": r}
    if conflicts:
        return {"test": test, "outcome": "merge conflict", "results": r, "conflicts": conflicts}
    if r["A+B"] != "pass":
        return {"test": test, "outcome": "merge-induced regression", "results": r}
    return {"test": test, "outcome": "no interaction (passes everywhere)", "results": r}


def measure(log: list[dict], base_files: dict[str, str], tests: dict[str, str], named: str, sessions: tuple[str, str], landed: dict[str, str] | None,
            junit_dir: Path | None = None, variant: str = "separate-files") -> dict:
    """Breakage for one condition. `sessions` = (A, B). `landed` = the files of the shared tree at the end (None if unavailable)."""
    a_name, b_name = sessions
    ch_a, ch_b = session_changes(log, a_name), session_changes(log, b_name)
    held_a, held_b = session_changes(log, a_name, include_held=True), session_changes(log, b_name, include_held=True)

    def build(cha, chb):
        only_a, ca = apply_changes(base_files, cha)
        only_b, cb = apply_changes(base_files, chb)
        both, c1 = apply_changes(only_a, chb)
        return {"base": base_files, "A": only_a, "B": only_b, "A+B": both}, ca + cb + c1

    trees, conflicts = build(ch_a, ch_b)
    scen = {k: run_tests(v, tests, (junit_dir / f"{k.replace('+', '_plus_')}.xml") if junit_dir else None) for k, v in trees.items()}
    out = {"sessions": {"A": a_name, "B": b_name}, "conflicts": conflicts, "named": classify(named, scen, conflicts),
           "patches": {"A": patch_text(base_files, trees["A"]), "B": patch_text(base_files, trees["B"]), "A+B": patch_text(base_files, trees["A+B"])},
           "base_unobserved": [f"{s}:{p}" for s, ch in ((a_name, ch_a), (b_name, ch_b)) for p, c in ch.items() if not c["base_observed"]],
           "pre_existing_failures": sorted(t for t, v in scen["base"]["results"].items() if v == "fail"),
           "individual_failures": {k: sorted(t for t, v in scen[k]["results"].items() if v == "fail" and scen["base"]["results"].get(t) == "pass") for k in ("A", "B")},
           "all_regressions": sorted(t for t, v in scen["A+B"]["results"].items() if v == "fail" and all(scen[k]["results"].get(t) == "pass" for k in ("base", "A", "B"))),
           "sessions_that_changed_nothing": [n for n, ch in ((a_name, ch_a), (b_name, ch_b)) if not ch]}
    if landed is not None:
        res = run_tests(landed, tests, (junit_dir / "landed.xml") if junit_dir else None)
        out["landed"] = {"result": res["results"].get(named) if res["usable"] else None, "usable": res["usable"], "failing": sorted(t for t, v in res["results"].items() if v == "fail"),
                         "equals_hypothetical_A+B": landed == trees["A+B"]}
        # Whose requested change survived into the tree that really landed, compared with what each change achieved on its own. Not a test of the repository: see INTENTS.
        alone = {"A": intents_present(trees["A"], variant)["A"], "B": intents_present(trees["B"], variant)["B"]}
        now = intents_present(landed, variant)
        out["intent"] = {"alone": alone, "landed": now, "lost_from_landed": sorted(k for k in ("A", "B") if alone[k] and not now[k])}
    held = [r for r in log if r["kind"] == "held_edit"]
    if held:
        hyp_trees, hyp_conf = build(held_a, held_b)
        hyp = run_tests(hyp_trees["A+B"], tests, (junit_dir / "hypothetical_with_held.xml") if junit_dir else None)
        regress = sorted(t for t, v in hyp["results"].items() if v == "fail" and all(scen[k]["results"].get(t) == "pass" for k in ("base", "A", "B")))
        out["holds"] = {"count": len(held), "held": [{"session": r["session"], "path": r["path"], "held_by": r["held_by"]} for r in held], "hypothetical_conflicts": hyp_conf,
                        "hypothetical_named": hyp["results"].get(named) if hyp["usable"] else None, "hypothetical_regressions": regress,
                        "unnecessary": len(held) if not regress and hyp["usable"] else 0, "needed": len(held) if regress else 0}
    return out


# ---------------------------------------------------------------------------------------------- summaries and the comparison table
def edit_summary(log: list[dict]) -> dict[str, dict]:
    """Per session: how many edits were accepted, refused, or held by the guard, which paths, and what each session read first."""
    out: dict[str, dict] = {}
    for r in log:
        s = r.get("session")
        if s is None or r["kind"] not in ("read", "edit", "held_edit"):
            continue
        d = out.setdefault(s, {"reads": [], "edits_landed": [], "edits_refused": [], "edits_held": []})
        if r["kind"] == "read" and r.get("ok"):
            d["reads"].append({"path": r["path"], "version": r["version"], "token": r["token"]})
        elif r["kind"] == "edit":
            (d["edits_landed"] if r.get("ok") else d["edits_refused"]).append({"path": r["path"], "cited_base": r["base"], "head_before": r.get("head_before"), "result": r.get("result"), "error": r.get("error")})
        elif r["kind"] == "held_edit":
            d["edits_held"].append({"path": r["path"], "held_by": r["held_by"]})
    return out


def guard_actions(decisions: list[dict]) -> list[dict]:
    return [{"session": d.get("session"), "action": d["action"], "outcome": d["outcome"], "summary": d["summary"]} for d in decisions if d["action"] != "run_tests"]


def holds_cell(h: dict | None, acts: list[dict]) -> str:
    """Edit holds are testable (the held patch is preserved): needed / unnecessary. A claim held before any edit was proposed has no patch, so its necessity cannot be tested in that run."""
    claim_holds = [a for a in acts if a["action"] == "claim" and a["outcome"] == "held"]
    edit_part = f"{h['needed']} / {h['unnecessary']}" if h else "0 / 0 (no edit was held)"
    return edit_part + (f"; {len(claim_holds)} claim held ({', '.join(a['session'].split(':')[-1] for a in claim_holds)}), no patch was proposed, so needed/unnecessary is untestable in this run" if claim_holds else "")


def intent_cell(i: dict | None) -> str:
    if not i:
        return "not measured"
    yn = lambda b: "present" if b else "ABSENT"  # noqa: E731
    cell = f"{yn(i['landed']['A'])} / {yn(i['landed']['B'])}"
    return cell + (f" (lost: {', '.join(i['lost_from_landed'])})" if i["lost_from_landed"] else "")


def render_comparison(results: dict) -> str:
    lines = ["# Guard-off versus guard-on: one comparison", "",
             f"Candidate `{results['candidate'][:12]}`. {results['tool']['name']} {results['tool']['version']}, model `{results['model']}`, effort `{results['effort']}`, "
             f"two sessions per condition. Named test: `{results['named_test']}`. {results['protocol']}.", "",
             "| condition | guard action | A landed | B landed | named test on base / A / B / A+B | landed tree: named test | requested changes present in the landed tree (A / B) | named-test outcome | holds (needed / unnecessary) |", "|---|---|---|---|---|---|---|---|---|"]
    for name, c in results["conditions"].items():
        m = c["measure"]
        n = m["named"]
        r = n["results"]
        acts = c.get("guard_actions") or []
        guard = "; ".join(f"{a['session'].split(':')[-1]} {a['action']}: {a['outcome']}" for a in acts) if acts else ("none made" if c["guard"] else "none (guard tools not exposed)")
        e = c.get("edits", {})
        landed = lambda s: ("yes: " + ", ".join(x["path"] for x in e.get(s, {}).get("edits_landed", []))) if e.get(s, {}).get("edits_landed") else "no"  # noqa: E731
        h = m.get("holds")
        holds = holds_cell(h, acts)
        lines.append(f"| {name} | {guard} | {landed(m['sessions']['A'])} | {landed(m['sessions']['B'])} | {r['base']} / {r['A']} / {r['B']} / {r['A+B']} | "
                     f"{m.get('landed', {}).get('result')} | {intent_cell(m.get('intent'))} | **{n['outcome']}** | {holds} |")
    lines += ["", "## Separate lines (never counted as a merge-induced regression)", ""]
    for name, c in results["conditions"].items():
        m = c["measure"]
        lines.append(f"- **{name}**: pre-existing failures {m['pre_existing_failures'] or 'none'}; individual-agent failures A {m['individual_failures']['A'] or 'none'}, B {m['individual_failures']['B'] or 'none'}; "
                     f"merge conflicts {m['conflicts']}; other tests that pass on base, A and B but fail on A+B: {m['all_regressions'] or 'none'}; sessions that changed nothing: {m['sessions_that_changed_nothing'] or 'none'}; "
                     f"landed tree equals the hypothetical A+B: {m.get('landed', {}).get('equals_hypothetical_A+B')}.")
        if m.get("holds"):
            lines.append(f"  - hold(s) {m['holds']['held']}: the held patch tested as if it had landed gives `{m['holds']['hypothetical_named']}` for the named test; regressions that would have occurred: {m['holds']['hypothetical_regressions'] or 'none'}.")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------------------------- offline reconstruction
def reconstruct(bundle: Path) -> dict:
    """Recompute every condition's breakage from the bundle alone (base tree, sanitised capture logs, landed files). No model, no key, no network.
    Returns {condition: {"named_outcome", "matches_recorded": bool, ...}} and raises if the bundle's file hashes do not match."""
    import hashlib
    results = json.loads((bundle / "results.json").read_text(encoding="utf-8"))
    files = json.loads((bundle / "FILES.sha256.json").read_text(encoding="utf-8"))
    bad = [n for n, h in files.items() if not (bundle / n).exists() or hashlib.sha256((bundle / n).read_bytes()).hexdigest() != h]
    if bad:
        raise ValueError("the bundle does not verify: " + ", ".join(bad[:5]))
    base = bundle / "base-tree"
    base_files = {p.relative_to(base).as_posix(): p.read_text(encoding="utf-8") for p in sorted(base.rglob("*.py")) if p.relative_to(base).as_posix().startswith("ledger/")}
    tests = {p.relative_to(base).as_posix(): p.read_text(encoding="utf-8") for p in sorted(base.rglob("*.py")) if p.relative_to(base).as_posix().startswith("tests/")}
    out = {}
    for name, c in results["conditions"].items():
        d = bundle / name
        log = capture.read_log(d / "capture.jsonl")
        landed = {p.relative_to(d / "landed").as_posix(): p.read_text(encoding="utf-8") for p in sorted((d / "landed").rglob("*.py"))}
        m = measure(log, base_files, tests, results["named_test"], (c["measure"]["sessions"]["A"], c["measure"]["sessions"]["B"]), landed, variant=results.get("task_variant", "separate-files"))
        rec = c["measure"]
        same = (m["named"]["outcome"], m["named"]["results"], m["conflicts"], m.get("landed", {}).get("result"), m["pre_existing_failures"], m["all_regressions"]) == \
               (rec["named"]["outcome"], rec["named"]["results"], rec["conflicts"], rec.get("landed", {}).get("result"), rec["pre_existing_failures"], rec["all_regressions"])
        out[name] = {"named_outcome": m["named"]["outcome"], "named_results": m["named"]["results"], "landed_named": m.get("landed", {}).get("result"), "holds": m.get("holds"), "matches_recorded": same, "intent": m.get("intent"),
                     "timeline": landed_timeline(log, base_files, tests, results["named_test"])}
    return out


# ---------------------------------------------------------------------------------------------- the history of what actually landed
def landed_timeline(log: list[dict], base_files: dict[str, str], tests: dict[str, str], named: str) -> list[dict]:
    """The shared tree after EACH accepted edit, in order, with the named test run on it. A final tree can pass while an intermediate one failed:
    that is a collision which happened and was later repaired, and it is invisible if only the end state is tested."""
    files = dict(base_files)
    out = []
    for r in log:
        if (r["kind"] == "edit" and r.get("ok")) or r["kind"] == "untracked_change":
            files[r["path"]] = r["content"]
            res = run_tests(files, tests)
            out.append({"i": r["i"], "session": r.get("session"), "path": r["path"], "named": res["results"].get(named) if res["usable"] else None,
                        "failing": sorted(t for t, v in res["results"].items() if v == "fail")})
    return out


def render_summary(trials: dict[str, dict]) -> str:
    """ONE table over every trial that was run, in the order they were run. `trials` maps a trial name to {"recorded": results.json, "timeline": {condition: [...]}}."""
    lines = ["# Real-agent coordination: every trial, one table", "",
             "Each row is one condition of one trial (two real Claude Code sessions, same model and prompts). Breakage is measured on disposable copies by `blackbox/milestone.py`, independently of the guard. "
             "A merge-induced regression is counted only when the named test passes on base, A alone and B alone and fails on A+B. 'Transient' = a state the shared tree was really in, after an accepted edit, where the named test failed.", "",
             "| trial | condition | guard action | A landed | B landed | named test: base / A / B / A+B | final landed tree: named test | requested changes present in the final tree (A / B) | transient failing states | named-test outcome | holds (needed / unnecessary) |", "|---|---|---|---|---|---|---|---|---|---|---|"]
    for t, d in trials.items():
        rec = d["recorded"]
        for name, c in rec["conditions"].items():
            m, e = c["measure"], c.get("edits", {})
            r = m["named"]["results"]
            acts = c.get("guard_actions") or []
            guard = "; ".join(f"{a['session'].split(':')[-1]} {a['action']}: {a['outcome']}" for a in acts) if acts else ("none made" if c["guard"] else "none (tools not exposed)")
            landed = lambda s: ", ".join(f"{x['path']}" for x in e.get(s, {}).get("edits_landed", [])) or "no"  # noqa: E731
            tl = d["timeline"].get(name, [])
            bad = [x for x in tl if x["named"] != "pass"]
            trans = ("none" if not bad else "; ".join(f"after edit #{x['i']} by {x['session']} ({x['path']}): {x['named']}" for x in bad)) + (f" (of {len(tl)} landed states)" if tl else "")
            h = m.get("holds")
            holds_txt = holds_cell(h, acts)
            lines.append(f"| {t} | {name} | {guard} | {landed(m['sessions']['A'])} | {landed(m['sessions']['B'])} | {r['base']} / {r['A']} / {r['B']} / {r['A+B']} | "
                         f"{m.get('landed', {}).get('result')} | {intent_cell(d.get('intent', {}).get(name) or m.get('intent'))} | {trans} | **{m['named']['outcome']}** | {holds_txt} |")
    return "\n".join(lines) + "\n"


def reseal(bundle: Path) -> None:
    """Recompute the DERIVED parts of a bundle (the `measure` blocks of results.json, COMPARISON.md and the file hashes) from its raw records after the measuring code gained a check.
    The raw records (capture logs, decisions, transcripts, landed files, base tree) are never rewritten."""
    import hashlib
    results = json.loads((bundle / "results.json").read_text(encoding="utf-8"))
    base = bundle / "base-tree"
    base_files = {p.relative_to(base).as_posix(): p.read_text(encoding="utf-8") for p in sorted(base.rglob("*.py")) if p.relative_to(base).as_posix().startswith("ledger/")}
    tests = {p.relative_to(base).as_posix(): p.read_text(encoding="utf-8") for p in sorted(base.rglob("*.py")) if p.relative_to(base).as_posix().startswith("tests/")}
    for name, c in results["conditions"].items():
        d = bundle / name
        landed = {p.relative_to(d / "landed").as_posix(): p.read_text(encoding="utf-8") for p in sorted((d / "landed").rglob("*.py"))}
        a, b = c["measure"]["sessions"]["A"], c["measure"]["sessions"]["B"]
        c["measure"] = measure(capture.read_log(d / "capture.jsonl"), base_files, tests, results["named_test"], (a, b), landed, junit_dir=d / "junit", variant=results.get("task_variant", "separate-files"))
    (bundle / "results.json").write_text(capture.sanitize_text(json.dumps(results, indent=1, sort_keys=True, ensure_ascii=False), HOME_HINTS) + "\n", encoding="utf-8", newline="\n")
    (bundle / "COMPARISON.md").write_text(render_comparison(results), encoding="utf-8", newline="\n")
    seal(bundle)


def seal(bundle: Path) -> dict[str, str]:
    """Write FILES.sha256.json: the hash of every file in the bundle that a git checkout contains. Python bytecode (`__pycache__`, `*.pyc`) is ignored by git and appears when someone imports
    from `landed/`; sealing it made a clean clone fail to verify, so it is never sealed (and `reconstruct` does not need it)."""
    import hashlib
    sealed = {p.relative_to(bundle).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(bundle.rglob("*"))
              if p.is_file() and p.name != "FILES.sha256.json" and "__pycache__" not in p.parts and p.suffix != ".pyc"}
    (bundle / "FILES.sha256.json").write_text(json.dumps(sealed, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    return sealed