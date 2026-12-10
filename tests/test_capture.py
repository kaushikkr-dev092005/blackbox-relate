"""The instrumented capture: versions at the actual read, declared bases, bypass, failed writes, sanitising, import twice, reconstruction."""
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from blackbox import capture, capture_bundle
from blackbox.cli import main
from blackbox.store import open_store
from blackbox.trace import hazards
from blackbox.trace.ingest import import_document

ROOT = Path(__file__).resolve().parents[1]
BUNDLE = ROOT / "examples" / "capture" / "fixture-bundle"
S = "app/settings.py"


@pytest.fixture()
def ws(tmp_path):
    tree = tmp_path / "t"
    (tree / "app").mkdir(parents=True)
    (tree / S).write_text("WORKERS = 2\nLOG_LEVEL = \"info\"\n", encoding="utf-8")
    return capture.CaptureWorkspace(tree, tmp_path / "log.jsonl", tool={"name": "test", "version": "0"})


def assess(log, tmp_path, run="r"):
    doc = capture.to_edits(log)
    store = tmp_path / "s.rl"
    import_document(doc, run, store)
    conn = open_store(store, read_only=True)
    try:
        return hazards.find(conn, run)
    finally:
        conn.close()


def test_a_read_returns_the_version_token_and_records_it_at_the_moment_of_the_read(ws):
    r = ws.read_file("alice", S)
    assert r["version"] == 0 and r["token"].startswith(f"{S}@v0:") and "WORKERS = 2" in r["content"]
    rec = [x for x in capture.read_log(ws.log_path) if x["kind"] == "read"][0]
    assert rec["label"]["version"] == "recorded" and rec["token"] == r["token"] and rec["sha256"] == capture.sha(r["content"])


def test_an_edit_records_declared_base_recorded_head_and_result_with_labels(ws):
    a, b = ws.read_file("alice", S), ws.read_file("bob", S)
    ws.edit_file("bob", S, "WORKERS = 4\n", base_token=b["token"], intent="raise")
    out = ws.edit_file("alice", S, "LOG_LEVEL = 1\n", base_token=a["token"])
    e = [x for x in capture.read_log(ws.log_path) if x["kind"] == "edit"]
    assert e[1]["base"] == {"token": a["token"], "version": 0} and e[1]["head_before"]["version"] == 1 and e[1]["result"]["version"] == 2 == out["version"]
    assert e[1]["label"]["base"] == "declared" and e[1]["label"]["head_before"] == "recorded" and e[1]["label"]["result"] == "recorded"
    assert e[0]["label"]["intent"] == "declared"


def test_two_sessions_on_the_same_path_the_stale_one_is_reported_with_its_exact_prior_edit(ws, tmp_path):
    a, b = ws.read_file("alice", S), ws.read_file("bob", S)
    ws.edit_file("bob", S, a["content"].replace("= 2", "= 4"), base_token=b["token"])
    ws.edit_file("alice", S, a["content"].replace("info", "debug"), base_token=a["token"])
    f = assess(capture.read_log(ws.log_path), tmp_path)
    (c,) = f["clobbered"]
    assert (c["reader"], c["other_agent"], c["effect"], c["end_state"]) == ("alice", "bob", "removed", "still missing")
    assert ["added", "WORKERS = 4"] in c["affected"]


def test_failed_writes_are_logged_with_ok_false_and_change_nothing(ws, tmp_path):
    a = ws.read_file("alice", S)
    with pytest.raises(capture.CaptureError):
        ws.edit_file("alice", S, "x\n", base_token="app/other.py@v0:000000000000")
    with pytest.raises(capture.CaptureError):
        ws.edit_file("alice", "../escape.py", "x\n", base_token=None)
    assert (ws.root / S).read_text(encoding="utf-8").startswith("WORKERS = 2")
    log = capture.read_log(ws.log_path)
    assert [x["ok"] for x in log if x["kind"] == "edit"] == [False, False]
    assert len([e for e in capture.to_edits(log)["events"] if e["kind"] == "write"]) == 0
    assert a["version"] == 0


def test_a_tool_bypass_becomes_a_version_with_an_unknown_writer(ws, tmp_path):
    a = ws.read_file("alice", S)
    (ws.root / S).write_text("WORKERS = 9\n", encoding="utf-8")                  # a shell command, not this tool
    ws.read_file("bob", S)
    log = capture.read_log(ws.log_path)
    (u,) = [x for x in log if x["kind"] == "untracked_change"]
    assert u["session"] == "unknown" and u["label"]["writer"] == "unknown" and u["after"]["version"] == 1 and u["noticed_by"] == "bob"
    ws.edit_file("alice", S, "WORKERS = 2\nx = 1\n", base_token=a["token"])         # alice built on v0; the head is v1, written by whoever bypassed the tool
    f = assess(capture.read_log(ws.log_path), tmp_path)
    assert [c["other_agent"] for c in f["clobbered"]] == ["unknown"], "the loss is attributed to the unknown writer, never to a guess"


def test_an_edit_without_a_token_has_no_base_and_is_unassessable_not_lost(ws, tmp_path):
    b = ws.read_file("bob", S)
    ws.edit_file("bob", S, "WORKERS = 4\n", base_token=b["token"])
    ws.edit_file("alice", S, "LOG = 1\n", base_token=None)
    f = assess(capture.read_log(ws.log_path), tmp_path)
    assert f["clobbered"] == [] and f["coverage"]["unassessable"] == 1


def test_git_and_junit_alone_cannot_say_what_was_read_but_the_instrumented_capture_can(tmp_path):
    repo = tmp_path / "g"
    repo.mkdir()
    run = lambda *a: subprocess.run(["git", "-C", str(repo), "-c", "user.name=ann", "-c", "user.email=a@example.com", *a], check=True, capture_output=True)  # noqa: E731
    run("init", "-q")
    (repo / "c.conf").write_text("workers=2\n")
    run("add", "-A"); run("commit", "-qm", "base")
    (repo / "c.conf").write_text("workers=4\n")
    run("commit", "-qam", "ops")
    (repo / "c.conf").write_text("workers=2\nport=1\n")
    run("commit", "-qam", "release")
    doc = capture.edits_from_git(repo, ["c.conf"])
    store = tmp_path / "g.rl"
    import_document(doc, "git", store)
    conn = open_store(store, read_only=True)
    git_found = hazards.find(conn, "git")
    conn.close()
    assert git_found["clobbered"] == [] and git_found["coverage"]["unassessable"] == 3          # the verdict needs a read; Git has none
    assert capture.supported_claims("git")["which bytes an agent had seen when it edited (read freshness)"] is False
    assert capture.supported_claims("instrumented")["which bytes an agent had seen when it edited (read freshness)"] is True
    assert capture.supported_claims("instrumented")["attribution survives edits made outside the tool"] is False


def test_raw_to_sanitised_removes_secrets_emails_home_paths_and_unrelated_files_and_stays_consistent(tmp_path):
    import importlib.util
    spec = importlib.util.spec_from_file_location("make_fixture", ROOT / "examples" / "capture" / "make_fixture.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    out = tmp_path / "b"
    mod.run(out)
    raw_text = (out / "capture.jsonl").read_text(encoding="utf-8")
    for needle in ("sk-DUMMY", "bob@example.com", "hunter2", "someone", "C:\\\\Users", "/Users/"):
        assert needle not in raw_text, needle
    assert "<redacted:api-key>" in raw_text and "<redacted:email>" in raw_text and "<redacted:secret>" in raw_text
    assert capture_bundle.verify_files(out) == []
    for rec in capture.read_log(out / "capture.jsonl"):                                  # hashes describe the sanitised bytes
        if rec["kind"] == "edit" and rec.get("ok"):
            assert capture.sha(rec["content"]) == rec["result"]["sha256"]
    assert not any("tests/" in r.get("path", "") for r in capture.read_log(out / "capture.jsonl")), "unrelated files must stay out"
    manifest = json.loads((out / "MANIFEST.json").read_text(encoding="utf-8"))
    assert manifest["kind"] == "scripted-fixture" and manifest["unobserved"] and manifest["prompts"] and manifest["scheduling"]


def test_the_committed_fixture_bundle_has_no_personal_data_and_is_labelled_a_fixture():
    text = "\n".join(p.read_text(encoding="utf-8") for p in BUNDLE.rglob("*") if p.is_file())
    assert not re.search(r"(?i)[a-z]:[\\/]+users|/home/|/Users/|@[\w-]+\.\w+|sk-[A-Za-z0-9]{10,}", text)
    assert json.loads((BUNDLE / "MANIFEST.json").read_text())["kind"] == "scripted-fixture"


def test_modifying_a_bundle_fails_verification_and_reconstruction(tmp_path):
    copy = tmp_path / "b"
    shutil.copytree(BUNDLE, copy)
    assert main(["capture", "verify", str(copy)]) == 0
    snap = next((copy / "snapshots").iterdir())
    snap.write_text(snap.read_text(encoding="utf-8") + "# tampered\n", encoding="utf-8")
    assert main(["capture", "verify", str(copy)]) == 1
    assert main(["capture", "reconstruct", str(copy), "--store", str(tmp_path / "s.rl")]) == 2


def test_reconstruction_in_a_second_process_matches_and_importing_twice_adds_nothing(tmp_path):
    store = tmp_path / "s.rl"
    cmd = [sys.executable, "-m", "blackbox", "capture", "reconstruct", str(BUNDLE), "--store", str(store), "--json"]
    first = subprocess.run(cmd, capture_output=True, text=True, cwd=ROOT)
    second = subprocess.run(cmd, capture_output=True, text=True, cwd=ROOT)
    assert first.returncode == 3 == second.returncode          # exit 3: a supported lost update was found (the planted loss of the fixture)
    a, b = json.loads(first.stdout), json.loads(second.stdout)
    assert a["imported"] is True and b["imported"] is False and a["head_hash"] == b["head_hash"] and a["events"] == b["events"] == 11
    conn = open_store(store, read_only=True)
    try:
        assert conn.execute("MATCH (e:Event {run: 'capture'}) RETURN count(e) AS n").single()["n"] == 11
        assert conn.execute("MATCH (r:Run) RETURN count(r) AS n").single()["n"] == 1
    finally:
        conn.close()
    verdicts = {x["write_seq"]: x["verdict"] for x in a["assessments"]}
    assert sorted(verdicts.values()) == ["clean", "clean", "lost_update", "stale_read_preserved", "unassessable", "unassessable"]


def test_an_interrupted_import_leaves_the_store_consistent_and_a_retry_succeeds(tmp_path, monkeypatch):
    from blackbox.trace import recorder
    store = tmp_path / "s.rl"
    real = recorder.write_run
    calls = {"n": 0}

    def flaky(conn, engine, run, **kw):
        calls["n"] += 1
        real(conn, engine, run, **kw)
        raise OSError("disk went away halfway")
    monkeypatch.setattr(recorder, "write_run", flaky)
    with pytest.raises(OSError):
        capture_bundle.reconstruct(BUNDLE, store, "cap")
    conn = open_store(store, read_only=True)
    try:
        assert conn.execute("MATCH (n:Event) RETURN count(n) AS n").single()["n"] == 0, "a half-written run was left behind"
    finally:
        conn.close()
    monkeypatch.setattr(recorder, "write_run", real)
    assert capture_bundle.reconstruct(BUNDLE, store, "cap")["imported"] is True
    assert capture_bundle.reconstruct(BUNDLE, store, "cap")["imported"] is False


def test_a_different_log_under_the_same_run_id_is_refused(tmp_path):
    store = tmp_path / "s.rl"
    capture_bundle.reconstruct(BUNDLE, store, "cap")
    doc = capture.to_edits(capture.read_log(BUNDLE / "capture.jsonl"))
    doc["events"] = doc["events"][:-1]
    with pytest.raises(ValueError, match="already exists"):
        import_document(doc, "cap", store, idempotent=True)


def test_tests_are_recorded_with_outcomes_a_tree_digest_and_a_revision(ws):
    (ws.root / "tests").mkdir()
    (ws.root / "tests" / "test_a.py").write_text("def test_ok():\n    assert True\n\n\ndef test_bad():\n    assert False\n", encoding="utf-8")
    r = ws.run_tests("alice", ["tests"], revision="abc123")
    rec = [x for x in capture.read_log(ws.log_path) if x["kind"] == "test"][0]
    assert rec["results"] == {"tests/test_a.py::test_ok": "pass", "tests/test_a.py::test_bad": "fail"} and rec["revision"] == "abc123" and len(rec["tree_sha256"]) == 64
    assert r["returncode"] == 1
