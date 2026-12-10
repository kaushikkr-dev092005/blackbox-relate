"""The recorded real-agent trials (evals/milestone): matched protocol, sealed files, offline reconstruction, and what the evidence does and does not show."""
import json
import os
import re
import shutil
from pathlib import Path

import pytest

from blackbox import capture, milestone

ROOT = Path(__file__).resolve().parents[1]
M = ROOT / "evals" / "milestone"
SEPARATE = ["trial", "trial-barrier", "trial-barrier-overlap"]       # agents edit different files
SHARED = ["trial-shared-file", "live-trial-ab99723"]                    # agent B must also edit the file agent A changes: a real lost update (guard off), a held claim (guard on)
TRIALS = SEPARATE + SHARED
NAMED = "tests/test_export.py::test_export_csv_row_has_three_columns"


def results(t):
    return json.loads((M / t / "results.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("t", TRIALS)
def test_each_trial_is_matched_between_the_two_conditions_except_for_the_guard_tools(t):
    r = results(t)
    off, on = r["conditions"]["guard-off"], r["conditions"]["guard-on"]
    assert off["source_commit"] == on["source_commit"] == r["candidate"], "both conditions start from copies of the same commit"
    assert set(on["tools"]) - set(off["tools"]) == {"check_edit", "claim_files", "release_claim", "renew_claim", "claims_status"} and set(off["tools"]) <= set(on["tools"])
    for key in ("A", "B"):
        assert off["sessions"][key]["prompt"] == on["sessions"][key]["prompt"] == r["tasks"][key]
        a, b = off["sessions"][key]["command"], on["sessions"][key]["command"]
        flags = lambda c: [x for x in c if x.startswith("--") and x not in ("--session-id", "--mcp-config", "--allowedTools")]   # noqa: E731
        assert flags(a) == flags(b), "same model, effort, budget and permission flags"
        assert a[a.index("--model") + 1] == b[b.index("--model") + 1] == r["model"]
    ids = [c["sessions"][k]["session_id"] for c in (off, on) for k in ("A", "B")]
    assert len(set(ids)) == 4 and all(len(i) == 36 for i in ids), "four distinct real sessions per trial"
    assert r["named_test"] == NAMED and r["tool"]["name"] == "Claude Code"


@pytest.mark.parametrize("t", TRIALS)
def test_the_recorded_files_are_sealed_and_free_of_machine_names(t):
    files = json.loads((M / t / "FILES.sha256.json").read_text(encoding="utf-8"))
    import hashlib
    assert files and all(hashlib.sha256((M / t / n).read_bytes()).hexdigest() == h for n, h in files.items())
    blob = "\n".join(p.read_text(encoding="utf-8", errors="ignore") for p in (M / t).rglob("*") if p.is_file() and p.suffix in (".json", ".xml", ".jsonl", ".md"))
    for needle in ("hostname=", "C:\\\\Users", "@gmail", *[h for h in os.environ.get("BLACKBOX_SCRUB_HINTS", "").split(",") if h]):      # BLACKBOX_SCRUB_HINTS: the owner's own names, for a local pre-release check
        assert needle not in blob, needle
    assert not re.search(r"(?i)[a-z]:[\\\\/]+users[\\\\/]+(?!<)[^\\\\/\s\"']+|/(?:home|Users)/(?!<)[A-Za-z0-9_.-]+", blob), "a private path survived"


def test_the_overlap_trial_really_overlapped_and_shows_a_transient_collision_that_the_agent_repaired():
    r = results("trial-barrier-overlap")
    for cond in ("guard-off", "guard-on"):
        log = capture.read_log(M / "trial-barrier-overlap" / cond / "capture.jsonl")
        first_reads = {}
        for x in log:
            if x["kind"] == "request" and x["tool"] == "read_file":
                first_reads.setdefault(x["session"], x["ts"])
        first_edit = min(x["ts"] for x in log if x["kind"] == "request" and x["tool"] == "edit_file")
        assert len(first_reads) == 2 and max(first_reads.values()) < first_edit, "both sessions had read before either edit arrived"
    off = capture.read_log(M / "trial-barrier-overlap" / "guard-off" / "capture.jsonl")
    base = M / "trial-barrier-overlap" / "base-tree"
    files = {p.relative_to(base).as_posix(): p.read_text(encoding="utf-8") for p in base.rglob("*.py")}
    tl = milestone.landed_timeline(off, {k: v for k, v in files.items() if k.startswith("ledger/")}, {k: v for k, v in files.items() if k.startswith("tests/")}, NAMED)
    assert [x["named"] for x in tl] == ["pass", "fail", "pass"] and tl[1]["session"] == "agent-b" and tl[0]["session"] == "agent-a"
    assert r["conditions"]["guard-off"]["measure"]["named"]["outcome"] == "no interaction (passes everywhere)", "the FINAL change passes: the collision was repaired before the end"


def test_in_the_separate_file_trials_no_guard_action_changed_what_landed_and_no_hold_occurred():
    for t in SEPARATE:
        r = results(t)
        for name, c in r["conditions"].items():
            m = c["measure"]
            assert "holds" not in m, f"{t}/{name}: a hold would have been reported with its hypothetical outcome"
            assert m["named"]["outcome"] == "no interaction (passes everywhere)" and m["named"]["results"] == {"base": "pass", "A": "pass", "B": "pass", "A+B": "pass"}
            assert m["landed"]["result"] == "pass" and m["conflicts"] == 0 and m["pre_existing_failures"] == [] and m["all_regressions"] == []
            assert all(e.get("edits_held", []) == [] for e in c["edits"].values())
            if not c["guard"]:
                assert c["guard_actions"] == []
            else:
                assert {a["outcome"] for a in c["guard_actions"]} <= {"allow", "granted", "released"}, "the guard never advised or held: nothing to prevent"


def test_every_separate_file_trial_kept_both_agents_changes_in_both_conditions():
    for t in SEPARATE:
        for name, c in results(t)["conditions"].items():
            i = c["measure"]["intent"]
            assert i["landed"] == {"A": True, "B": True} and i["lost_from_landed"] == [], f"{t}/{name}"


@pytest.mark.parametrize("t", SHARED)
def test_shared_file_trial_guard_off_really_lost_agent_as_change_and_no_test_noticed(t):
    r = results(t)
    assert r["task_variant"] == "shared-file" and r["named_test"] == NAMED
    off = r["conditions"]["guard-off"]["measure"]
    assert off["landed"]["result"] == "pass" and off["all_regressions"] == [] and off["named"]["results"]["base"] == "pass", "every test in the repository passes on the landed tree"
    assert off["intent"]["alone"] == {"A": True, "B": True} and off["intent"]["landed"] == {"A": False, "B": True} and off["intent"]["lost_from_landed"] == ["A"], "A's thousands separator is gone"
    assert off["conflicts"] == 1 and off["named"]["outcome"] == "merge conflict", "git cannot merge the two patches (adjacent hunks); this is reported separately, never as a regression"
    log = capture.read_log(M / t / "guard-off" / "capture.jsonl")
    edits = [x for x in log if x["kind"] == "edit" and x["path"] == "ledger/money.py"]
    assert [(e["session"], e["base"]["version"], e["head_before"]["version"]) for e in edits] == [("agent-a", 0, 0), ("agent-b", 0, 1)], "B wrote on a base that was already one version old"
    doc = capture.to_edits(log)
    from blackbox.evals import attribution
    case = {"id": "x", "group": "g", "title": "t", "initial_files": doc["initial_files"], "events": doc["events"], "labels": {}, "oracle": None}
    assert attribution.predict_blackbox([case])["blackbox"]["x"][5] == "loss"


@pytest.mark.parametrize("t", SHARED)
def test_shared_file_trial_guard_on_held_agent_b_at_the_claim_and_b_proposed_no_patch(t):
    r = results(t)
    on = r["conditions"]["guard-on"]
    acts = [(a["session"], a["action"], a["outcome"]) for a in on["guard_actions"]]
    assert ("agent-b", "claim", "held") in acts and not any(o == "hold" for _, a, o in acts if a == "check_edit")
    m = on["measure"]
    assert "holds" not in m, "no EDIT was held, so there is no held patch whose hypothetical combination could be tested"
    assert m["sessions_that_changed_nothing"] == ["agent-b"] and m["intent"]["landed"] == {"A": True, "B": False}
    assert m["landed"]["result"] == "pass" and m["all_regressions"] == []


def test_reconstruction_runs_offline_from_the_bundle_alone_and_matches_what_was_recorded(tmp_path):
    out = milestone.reconstruct(M / "trial-barrier-overlap")
    assert set(out) == {"guard-off", "guard-on"} and all(v["matches_recorded"] for v in out.values())
    for t in SHARED:
        sf = milestone.reconstruct(M / t)
        assert all(v["matches_recorded"] for v in sf.values()) and sf["guard-off"]["intent"]["lost_from_landed"] == ["A"]
    assert [x["named"] for x in out["guard-off"]["timeline"]] == ["pass", "fail", "pass"] and [x["named"] for x in out["guard-on"]["timeline"]] == ["pass", "pass"]


def test_a_modified_bundle_does_not_reconstruct(tmp_path):
    copy = tmp_path / "t"
    shutil.copytree(M / "trial-barrier-overlap", copy)
    p = copy / "guard-on" / "capture.jsonl"
    p.write_text(p.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="does not verify"):
        milestone.reconstruct(copy)


def test_the_comparison_table_is_what_the_recorded_data_renders_to():
    summary = {t: {"recorded": results(t), "timeline": {}} for t in SEPARATE}
    text = milestone.render_summary(summary)
    assert text.count("**no interaction (passes everywhere)**") == 6 and "no interaction (passes everywhere)" in text and "0 / 0 (no edit was held)" in text
    on = (M / "COMPARISON.md").read_text(encoding="utf-8")
    assert "trial-barrier-overlap | guard-off" in on and "after edit #14 by agent-b (ledger/export.py): fail (of 3 landed states)" in on


def test_the_store_check_evidence_is_the_verified_result():
    ev = json.loads((M / "store-check.json").read_text(encoding="utf-8"))
    assert ev["run_count"] == ev["pin_count"] == 11 and ev["run_ids_match_pin_ids"] and ev["all_original_eight_identical"] and ev["new_runs"] == ["config-kept", "config-lost", "config-withheld"]
    assert ev["kept_control_has_clobbered_edge"] is False and ev["verify_cli"]["exit_code"] == 0
    assert all(c["pass"] for c in ev["controls"].values())
    r = ev["rebuild_twice"]
    assert r["edge_sets_identical_after_each_rebuild"] and r["verdicts_identical"] and r["event_chain_heads_identical_to_committed_pins"] and r["all_chains_verify_after_rebuild"]
    assert r["kept_control_has_clobbered_edge_after_rebuild"] is False and ev["committed_store_untouched"] is True


@pytest.mark.parametrize("t", TRIALS)
def test_a_seal_lists_only_files_a_clean_checkout_contains(t):
    """Regression: a sealed list once included `__pycache__/*.pyc` (created by importing from landed/), which git ignores, so a fresh clone failed `milestone all` with 'the bundle does not verify'."""
    import subprocess
    sealed = json.loads((M / t / "FILES.sha256.json").read_text(encoding="utf-8"))
    assert not [n for n in sealed if "__pycache__" in n or n.endswith(".pyc")]
    tracked = set(subprocess.run(["git", "ls-files", "--", str(M / t)], cwd=ROOT, capture_output=True, text=True, check=True).stdout.splitlines())
    if tracked:        # not a git checkout (an exported tarball) -> nothing to compare
        missing = [n for n in sealed if (M / t / n).relative_to(ROOT).as_posix() not in tracked]
        assert missing == [], "sealed files that git does not track: " + ", ".join(missing[:5])


def test_the_guard_off_ab_report_is_malformed_and_the_independent_rerun_is_valid():
    """The sealed A_plus_B.xml is kept byte for byte even though it is not well-formed XML; the addendum holds a valid rerun and says what it shows."""
    import hashlib
    import xml.etree.ElementTree as ET
    bundle, add = M / "live-trial-ab99723", M / "live-trial-ab99723-addendum"
    info = json.loads((add / "ARTIFACTS.json").read_text(encoding="utf-8"))
    original = bundle / "guard-off" / "junit" / "A_plus_B.xml"
    sealed = json.loads((bundle / "FILES.sha256.json").read_text(encoding="utf-8"))
    assert hashlib.sha256(original.read_bytes()).hexdigest() == info["original_malformed"]["sha256"] == sealed["guard-off/junit/A_plus_B.xml"]
    with pytest.raises(ET.ParseError):
        ET.parse(original)
    rerun = add / "guard-off.A_plus_B.independent.xml"
    assert hashlib.sha256(rerun.read_bytes()).hexdigest() == info["independent_rerun_published_copy"]["sha256"]
    suite = ET.parse(rerun).getroot().find("testsuite")
    assert (suite.get("tests"), suite.get("errors"), suite.get("failures"), suite.get("skipped")) == ("3", "3", "0", "0")
    names = [t.get("name") for t in suite.iter("testcase")]
    assert names == ["tests.test_export", "tests.test_invoice", "tests.test_money"] and all(t.find("error") is not None for t in suite.iter("testcase"))
    assert not any("test_export_csv_row_has_three_columns" in n for n in names) and info["result"]["named_test_ran"] is False
    assert info["independent_rerun_origin"]["revision"].startswith("ab997239863d") and info["independent_rerun_origin"]["exit_code"] == 2
    assert "path" not in info["independent_rerun_as_produced"] and info["independent_rerun_as_produced"]["published"] is False, "the reviewer's raw file (it names the reviewer's machine) is not published"
    assert not (add / "FILES.sha256.json").exists() and "live-trial-ab99723-addendum" not in json.dumps(sealed), "the addendum is outside the sealed bundle"


def test_scrubbed_test_reports_are_well_formed_xml():
    import xml.etree.ElementTree as ET
    drive_path = "C:" + chr(92) + "Users" + chr(92) + "someone" + chr(92) + "x.py"          # built piecewise: a literal here would trip the repository's own privacy scan
    raw = "<testsuite host" + 'name="HOST"><testcase name="t"><error>File ' + drive_path + ", line 1</error></testcase></testsuite>"
    out = capture.scrub_report(raw, ["someone"])
    ET.fromstring(out)
    assert "someone" not in out and "hostname" not in out and "&lt;home&gt;" in out

