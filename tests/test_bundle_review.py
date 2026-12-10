"""The portable incident bundle, its verification, and the reviewer workflow (report and the rule that decides what validates an edit)."""
import hashlib
import json
import shutil
from pathlib import Path

import pytest

from blackbox import bundle, review
from blackbox.cli import main
from blackbox.trace import incident, reproduce

ROOT = Path(__file__).resolve().parents[1]
STORE = ROOT / "stores" / "trace.rl"


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    out = tmp_path_factory.mktemp("bundle") / "b"
    bundle.build(out)
    return out


def fresh_copy(built, tmp_path):
    dest = tmp_path / "clean-folder"
    shutil.copytree(built, dest)
    return dest


def test_a_bundle_verifies_in_a_clean_folder_with_nothing_but_itself(built, tmp_path, capsys):
    dest = fresh_copy(built, tmp_path)
    assert bundle.check(dest) == []
    assert main(["bundle", "verify", str(dest)]) == 0
    m = json.loads((dest / "MANIFEST.json").read_text(encoding="utf-8"))
    assert m["format"] == "blackbox-incident-bundle/1" and set(m["runs"]) >= {"planted", "fix-both-replay"} and m["source_revision"]["commit"]
    assert {v["version"] for v in m["scoped_versions"]} == {0, 1, 2} and all(v["path"] == "ledger/lineitem.py" for v in m["scoped_versions"])
    assert m["test_outcomes"]["original"]["failures"] == 5 and m["test_outcomes"]["both"]["failures"] == 0
    assert [e["type"] for e in m["evidence"]] == ["recorded", "derived", "precomputed-replay"]
    assert "python -m blackbox reproduce both" in m["reproduce"]


def test_the_scoped_versions_are_the_exact_bytes_of_the_edits_that_matter(built):
    m = json.loads((built / "MANIFEST.json").read_text(encoding="utf-8"))
    by = {v["version"]: (built / v["file"]).read_text(encoding="utf-8") for v in m["scoped_versions"]}
    assert "require_non_negative" not in by[0] and "require_non_negative" in by[1] and "require_non_negative" not in by[2]


@pytest.mark.parametrize("attack", ["store", "snapshot", "manifest-outcome", "file-list", "delete", "extra-file", "pins"])
def test_a_modified_artifact_fails_verification(built, tmp_path, attack):
    d = fresh_copy(built, tmp_path)
    if attack == "store":
        raw = bytearray((d / "trace.rl").read_bytes())
        raw[len(raw) // 2] ^= 0xFF
        (d / "trace.rl").write_bytes(bytes(raw))
    elif attack == "snapshot":
        p = next((d / "versions").iterdir())
        p.write_text(p.read_text(encoding="utf-8") + "# tampered\n", encoding="utf-8")
    elif attack == "manifest-outcome":
        m = json.loads((d / "MANIFEST.json").read_text(encoding="utf-8"))
        m["test_outcomes"]["original"]["failures"] = 0
        (d / "MANIFEST.json").write_text(json.dumps(m, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    elif attack == "file-list":
        files = json.loads((d / "FILES.sha256.json").read_text(encoding="utf-8"))
        files["trace.pins.json"] = "0" * 64
        (d / "FILES.sha256.json").write_text(json.dumps(files), encoding="utf-8")
    elif attack == "delete":
        next((d / "versions").iterdir()).unlink()
    elif attack == "extra-file":
        (d / "note.txt").write_text("hi", encoding="utf-8")
    elif attack == "pins":
        pins = json.loads((d / "trace.pins.json").read_text(encoding="utf-8"))
        pins["planted"] = "f" * 64
        (d / "trace.pins.json").write_text(json.dumps(pins, indent=2), encoding="utf-8")
    assert bundle.check(d) != [], attack
    assert main(["bundle", "verify", str(d)]) == 1


def test_a_consistent_rewrite_of_manifest_and_hashes_is_caught_only_by_the_pin_check_and_the_store(built, tmp_path):
    """The documented limit: someone who rewrites the bundle's file list AND the manifest AND the pins together makes a consistent forgery.
    What still fails is anything that must agree with the hash-chained store: edited snapshot text against the store's own bytes."""
    d = fresh_copy(built, tmp_path)
    p = next((d / "versions").iterdir())
    p.write_text(p.read_text(encoding="utf-8") + "# forged\n", encoding="utf-8")
    m = json.loads((d / "MANIFEST.json").read_text(encoding="utf-8"))
    for v in m["scoped_versions"]:
        if v["file"] == f"versions/{p.name}":
            v["sha256"] = hashlib.sha256(p.read_bytes()).hexdigest()
    (d / "MANIFEST.json").write_text(json.dumps(m, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    files = {q.relative_to(d).as_posix(): hashlib.sha256(q.read_bytes()).hexdigest() for q in sorted(d.rglob("*")) if q.is_file() and q.name != "FILES.sha256.json"}
    (d / "FILES.sha256.json").write_text(json.dumps(files, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    problems = bundle.check(d)
    assert any("does not match the store" in x for x in problems), problems


def test_the_source_recording_is_byte_identical_after_a_replay():
    before = hashlib.sha256(STORE.read_bytes()).hexdigest()
    s = reproduce.reproduce("ada")
    assert s["intact"] and hashlib.sha256(STORE.read_bytes()).hexdigest() == before
    assert (ROOT / "stores" / "trace.pins.json").exists()


# ---------------------------------------------------------------------------------------------- the reviewer rule
TREE = "a" * 64


def test_only_a_run_of_the_same_tree_that_ran_the_required_tests_and_passed_validates_the_edit():
    ok = review.validates(TREE, {"tree": TREE, "tests": {"t::a": "pass", "t::b": "pass"}}, ["t::a"])
    assert ok["status"] == "validated"
    assert review.validates(TREE, {"tree": "b" * 64, "tests": {"t::a": "pass"}}, ["t::a"])["status"] == "pending", "a result from another commit"
    unrelated = review.validates(TREE, {"tree": TREE, "tests": {"t::unrelated": "pass"}}, ["t::a"])
    assert unrelated["status"] == "pending" and "t::a" in unrelated["absent"], "a passing unrelated test"
    assert review.validates(TREE, {"tree": TREE, "tests": {"t::a": "fail"}}, ["t::a"])["status"] == "failed"
    assert review.validates(TREE, {"tree": TREE, "tests": {"t::a": "pass"}}, [])["status"] == "pending", "an empty selection is not a pass"
    assert review.validates(TREE, None, ["t::a"])["status"] == "pending"


def test_the_report_is_written_locally_by_default_and_says_the_edit_is_not_validated(tmp_path, monkeypatch):
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    out = tmp_path / "r.md"
    assert main(["bundle", "report", str(out)]) == 0
    assert not summary.exists(), "nothing is posted anywhere unless asked"
    text = out.read_text(encoding="utf-8")
    assert "5 of 42 tests fail" in text and "ada's edit #138" in text and "still missing" in text
    assert "could not be assessed" in text and "**failed**" in text and "test_negative_unit_price_is_rejected" in text
    assert "Open the evidence: https://kaushikkr-dev092005.github.io/blackbox-relate/incident.html?choice=original " in text and "| Apply both corrections | 0 of 42 |" in text
    assert "github.io/blackbox-relate/viewer/" not in text, "the published site has no /viewer/ folder"
    assert main(["bundle", "report", str(out), "--github-summary"]) == 0
    assert summary.exists() and "Incident review" in summary.read_text(encoding="utf-8")
