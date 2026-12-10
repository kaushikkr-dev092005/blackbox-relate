"""A portable, read-only bundle of the incident evidence, and the check that it is still what it claims to be.

    python -m blackbox bundle incident --out incident-bundle         # write it
    python -m blackbox bundle verify incident-bundle                 # in a clean folder, with no network and no model

What is inside: a copy of the trace store, a manifest with the source revision, the pinned head hash of every run, the SHA-256 of every file in the
bundle, the scoped file versions (the exact bytes of the edits that matter), the final test outcomes of each choice, typed evidence, and the exact
commands that reproduce the numbers. `verify` re-derives everything it can from the store itself, so a changed store, a changed snapshot, a changed
test outcome or a changed manifest each fail it.

What the pin authenticates: a run's `head_hash` is a hash chain over every event (its fields, its causal edges, the file versions it read and wrote).
If the stored events differ from the pinned head in ANY field, verification fails. What it does not authenticate: that the recording was honest in the
first place, or that the manifest and the pins were not replaced TOGETHER by someone who can rewrite the whole bundle. A pin is only as strong as the
place it is published (the README, a signed tag, CI); anyone who can edit both the store and the pin can produce a consistent forgery. This is
tamper-EVIDENCE for a bundle you got from somewhere else, not proof of authorship.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from pathlib import Path

from blackbox.store import open_store
from blackbox.trace import incident, verify

ROOT = Path(__file__).resolve().parents[1]
FORMAT = "blackbox-incident-bundle/1"


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _git_revision() -> dict:
    def g(*a):
        r = subprocess.run(["git", "-C", str(ROOT), *a], capture_output=True, text=True, encoding="utf-8")
        return r.stdout.strip() if r.returncode == 0 else None
    return {"commit": g("rev-parse", "HEAD"), "dirty": bool(g("status", "--porcelain")), "describe": g("describe", "--always", "--dirty")}


def scoped_versions(conn) -> list[dict]:
    """The exact bytes of the edits that matter: every version of every file the supported loss touched, with its writer."""
    out = []
    for loss in incident.rows(conn, incident.LOSS_VERSIONS, run=incident.RUN):
        for no, text, who in ((loss["before_no"], loss["before"], "recorded before the edits"), (loss["change_no"], loss["change"], f"{loss['other_agent']} (event #{loss['lost_event']})"),
                              (loss["after_no"], loss["after"], f"{loss['writer']} (event #{loss['write_seq']})")):
            out.append({"run": incident.RUN, "path": loss["path"], "version": no, "written_by": who, "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(), "content": text})
    return out


def build(out: Path, store: Path = ROOT / "stores" / "trace.rl", pins: Path = ROOT / "stores" / "trace.pins.json") -> dict:
    if out.exists():
        shutil.rmtree(out)
    (out / "versions").mkdir(parents=True)
    shutil.copy(store, out / "trace.rl")
    shutil.copy(pins, out / "trace.pins.json")
    conn = open_store(store, read_only=True)
    try:
        reports = verify.verify_store(conn, pins=json.loads(pins.read_text(encoding="utf-8")))
        if not all(r.ok for r in reports):
            raise ValueError("the source store does not verify; refusing to bundle it")
        versions = scoped_versions(conn)
        outcomes = {c["id"]: incident.summarise(conn, c) for c in incident.CHOICES}
        evidence = [{"type": "recorded", "what": "the three agents' events, their causal edges and file versions", "where": "trace.rl, run planted", "pinned": True},
                    {"type": "derived", "what": "read freshness, effect at the write and end state of every edit (assess/2)", "where": "Assessment nodes and CLOBBERED edges in trace.rl", "pinned": False,
                     "note": "derived data is recomputed from the recorded events by `blackbox hazards`; it is not covered by the hash chain"},
                    {"type": "precomputed-replay", "what": "the three counterfactual replays", "where": "trace.rl runs fix-race-replay, fix-hallucination-replay, fix-both-replay", "pinned": True,
                     "note": "produced by fork/intervene/taint/replay; reproduce with `python -m blackbox reproduce <ada|cy|both>`"}]
    finally:
        conn.close()
    for v in versions:
        name = f"{v['run']}__{v['path'].replace('/', '__')}@v{v['version']}"
        (out / "versions" / name).write_text(v.pop("content"), encoding="utf-8", newline="\n")
        v["file"] = f"versions/{name}"
    manifest = {"format": FORMAT, "source_revision": _git_revision(), "runs": {r.run: {"events": r.events, "head_hash": r.head} for r in reports}, "scoped_versions": versions,
                "test_outcomes": {k: {"failures": v["failures"], "tests": v["tests"], "failing": v["failing"], "flips": v.get("flips", []), "counts": v.get("counts")} for k, v in outcomes.items()},
                "evidence": evidence, "reproduce": [f"python -m blackbox reproduce {c['id']}" for c in incident.CHOICES],
                "verify": "python -m blackbox bundle verify <this folder>",
                "pin_note": "see the module docstring of blackbox/bundle.py: what the pin authenticates and what it does not"}
    (out / "MANIFEST.json").write_text(json.dumps(manifest, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    files = {p.relative_to(out).as_posix(): _sha(p) for p in sorted(out.rglob("*")) if p.is_file() and p.name != "FILES.sha256.json"}
    (out / "FILES.sha256.json").write_text(json.dumps(files, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    return manifest


def check(bundle: Path) -> list[str]:
    """Everything that is wrong with a bundle (empty = it is what it says). Needs only the bundle."""
    problems: list[str] = []
    try:
        files = json.loads((bundle / "FILES.sha256.json").read_text(encoding="utf-8"))
        manifest = json.loads((bundle / "MANIFEST.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return [f"not a bundle: {exc}"]
    for name, digest in files.items():
        p = bundle / name
        if not p.exists():
            problems.append(f"missing file {name}")
        elif _sha(p) != digest:
            problems.append(f"{name} was modified (hash differs from FILES.sha256.json)")
    extra = {p.relative_to(bundle).as_posix() for p in bundle.rglob("*") if p.is_file()} - set(files) - {"FILES.sha256.json"}
    problems += [f"unlisted file {n}" for n in sorted(extra)]
    if problems:
        return problems
    pins = json.loads((bundle / "trace.pins.json").read_text(encoding="utf-8"))
    if {k: v["head_hash"] for k, v in manifest["runs"].items()} != pins:
        problems.append("the manifest's run heads differ from trace.pins.json")
    conn = open_store(bundle / "trace.rl", read_only=True)
    try:
        for r in verify.verify_store(conn, pins=pins):
            if not r.ok:
                problems.append(f"run {r.run}: {r.problem}")
        for v in manifest["scoped_versions"]:
            row = incident.rows(conn, "MATCH (f:FileVersion {id: $id}) RETURN f.content AS c", id=f"{v['run']}:{v['path']}@v{v['version']}")
            if not row or hashlib.sha256(row[0]["c"].encode("utf-8")).hexdigest() != v["sha256"]:
                problems.append(f"scoped version {v['path']}@v{v['version']} does not match the store")
            if hashlib.sha256((bundle / v["file"]).read_bytes()).hexdigest() != v["sha256"]:
                problems.append(f"scoped version file {v['file']} does not match its recorded hash")
        for c in incident.CHOICES:
            s = incident.summarise(conn, c)
            m = manifest["test_outcomes"].get(c["id"])
            if m is None or (m["failures"], m["tests"], m["failing"]) != (s["failures"], s["tests"], s["failing"]):
                problems.append(f"test outcomes of {c['id']} in the manifest differ from the store")
            if c["replay"] and m is not None and m.get("flips") != s["flips"]:
                problems.append(f"test flips of {c['id']} in the manifest differ from the store")
    finally:
        conn.close()
    return problems
