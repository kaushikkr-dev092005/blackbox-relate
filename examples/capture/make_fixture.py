"""Build the LABELLED FIXTURE capture bundle: two scripted sessions on a tiny MIT-licensed project, through the instrumented tool.

This is a fixture, not a real session. No model runs. The two "sessions" are fixed sequences of tool calls with a coordination barrier
(each step waits for the previous one), written to exercise every case the capture must get right. A real session through Kiro CLI,
Claude Code or Codex is a separate bundle (kind "real-session") that the owner records with the instrumented tool; see docs/CAPTURE.md.

    python examples/capture/make_fixture.py [out_dir]

The raw log deliberately contains dummy secrets, an e-mail address and a home directory path so that the sanitiser has something to remove.
"""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from blackbox import capture, capture_bundle  # noqa: E402

LICENSE = "MIT License. Copyright (c) the Blackbox.relate fixture authors. Permission is hereby granted, free of charge, to use, copy, modify and distribute this software.\n"
FILES = {
    "app/__init__.py": "",
    "app/settings.py": "WORKERS = 2\nLOG_LEVEL = \"info\"\nTIMEOUT = 30\n",
    "app/limits.py": "MAX_UPLOAD = 10\nMAX_ITEMS = 100\n",
    "tests/test_settings.py": "from app import settings\n\n\ndef test_workers_were_raised():\n    assert settings.WORKERS == 4\n\n\ndef test_log_level_is_debug():\n    assert settings.LOG_LEVEL == \"debug\"\n",
    "tests/test_limits.py": "from app import limits\n\n\ndef test_upload_limit_raised():\n    assert limits.MAX_UPLOAD == 20\n\n\ndef test_items_limit_raised():\n    assert limits.MAX_ITEMS == 200\n",
}
PROMPTS = {
    "alice": "Set the log level to debug in app/settings.py and raise MAX_UPLOAD in app/limits.py to 20. (scripted; no model)",
    "bob": "Raise WORKERS to 4 in app/settings.py and MAX_ITEMS to 200 in app/limits.py. (scripted; no model)",
}


def run(out: Path) -> dict:
    work = Path(tempfile.mkdtemp(prefix="bbx-capture-fixture-"))
    try:
        tree = work / "project"
        for name, text in FILES.items():
            (tree / name).parent.mkdir(parents=True, exist_ok=True)
            (tree / name).write_text(text, encoding="utf-8", newline="\n")
        (tree / "LICENSE").write_text(LICENSE, encoding="utf-8")
        raw = work / "raw.jsonl"
        ws = capture.CaptureWorkspace(tree, raw, tool={"name": "scripted sessions", "version": "fixture/1", "model": None})
        S = "app/settings.py"
        # barrier 1: both sessions read settings.py before either writes
        a = ws.read_file("alice", S)
        b = ws.read_file("bob", S)
        # barrier 2: bob edits from his (current) read
        ws.edit_file("bob", S, b["content"].replace("WORKERS = 2", "WORKERS = 4"), base_token=b["token"], intent="raise workers; key sk-DUMMYDUMMYDUMMYDUMMY1234 for bob@example.com")
        # barrier 3: alice edits from her OUTDATED read and drops bob's change (a lost update)
        ws.edit_file("alice", S, a["content"].replace('"info"', '"debug"'), base_token=a["token"], intent="debug logging")
        # a failing read (a path outside the workspace) whose error text contains a home directory
        try:
            ws.read_file("alice", "..\\..\\Users\\someone\\secrets.txt")
        except capture.CaptureError:
            pass
        # a failing write: the base token names the wrong file
        try:
            ws.edit_file("bob", S, "WORKERS = 4\n", base_token="app/limits.py@v0:000000000000", intent="oops")
        except capture.CaptureError:
            pass
        # barrier 4: limits.py, a preserved change (alice's stale read, but bob keeps her change)
        la = ws.read_file("alice", "app/limits.py")
        lb = ws.read_file("bob", "app/limits.py")
        ws.edit_file("alice", "app/limits.py", la["content"].replace("MAX_UPLOAD = 10", "MAX_UPLOAD = 20"), base_token=la["token"])
        ws.edit_file("bob", "app/limits.py", lb["content"].replace("MAX_ITEMS = 100", "MAX_ITEMS = 200").replace("MAX_UPLOAD = 10", "MAX_UPLOAD = 20"), base_token=lb["token"])
        # a tool bypass: something other than the tool changes settings.py (a shell command, an editor)
        (tree / S).write_text((tree / S).read_text(encoding="utf-8") + "# edited by hand, password = hunter2hunter2\n", encoding="utf-8", newline="\n")
        a2 = ws.read_file("alice", S)                               # the tool notices a version nobody here wrote
        # an edit that cites no read: its base is unknown
        ws.edit_file("bob", S, a2["content"].replace("TIMEOUT = 30", "TIMEOUT = 60"), base_token=None, intent="timeout")
        ws.run_tests("alice", ["tests"], revision="fixture")
        meta = {"kind": "scripted-fixture", "tool": {"name": "scripted sessions (no model)", "version": "fixture/1"}, "prompts": PROMPTS,
                "scheduling": "controlled: four barriers, each step waits for the previous one; both sessions read before either writes",
                "boundaries": "every read and edit went through the instrumented tool; the one hand edit of settings.py bypassed it on purpose",
                "unobserved": ["the hand edit of app/settings.py (seen only as a changed hash, writer unknown)", "any model reasoning (there is no model)"],
                "license": "MIT (examples/capture/LICENSE)"}
        manifest = capture_bundle.build(raw, out, meta, keep_paths={*FILES, "app/settings.py"}, home_hints=["someone"])
        return manifest
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "examples" / "capture" / "fixture-bundle"
    m = run(target)
    print(f"wrote {target} ({len(m['snapshots'])} snapshots, {len(m['tests'])} test run(s))")
