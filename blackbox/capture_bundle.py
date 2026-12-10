"""Bundles of one capture: sanitised input, provenance, scoped content snapshots, test results, and a one-command reconstruction.

    python -m blackbox capture reconstruct <bundle> --store out.rl

needs no model, no key and no network: it re-imports the logged tool actions, re-assesses every edit, and re-checks every snapshot hash.
Replaying captured tool actions is deterministic. Running the model again is a different experiment and is never claimed here.
"""
from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

from blackbox import capture

FORMAT = "blackbox-capture-bundle/1"


def _sha_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def build(raw_log: Path, out: Path, meta: dict, keep_paths: set[str] | None = None, home_hints: list[str] | None = None) -> dict:
    """Write a bundle from a raw capture log. `meta` must say whether this is a real session or a labelled fixture, and by what tool."""
    for key in ("kind", "tool", "prompts", "scheduling", "boundaries", "unobserved"):
        if key not in meta:
            raise ValueError(f"bundle metadata needs {key!r}")
    if meta["kind"] not in ("real-session", "scripted-fixture"):
        raise ValueError("kind must be real-session or scripted-fixture")
    log = capture.sanitize_log(capture.read_log(raw_log), home_hints, keep_paths)
    if out.exists():
        shutil.rmtree(out)
    (out / "snapshots").mkdir(parents=True)
    lines = [json.dumps(r, sort_keys=True, ensure_ascii=False) for r in log]
    (out / "capture.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    snaps = {}
    for rec in log:
        if rec["kind"] in ("snapshot", "edit", "untracked_change") and rec.get("ok", True):
            ver = rec.get("version", (rec.get("result") or rec.get("after") or {}).get("version"))
            text = rec.get("content")
            if text is None or ver is None:
                continue
            name = f"{rec['path'].replace('/', '__')}@v{ver}"
            (out / "snapshots" / name).write_text(text, encoding="utf-8", newline="\n")
            snaps[name] = capture.sha(text)
    tests = [r for r in log if r["kind"] == "test"]
    manifest = {"format": FORMAT, "capture_format": capture.FORMAT, **{k: meta[k] for k in ("kind", "tool", "prompts", "scheduling", "boundaries", "unobserved")},
                "license": meta.get("license", ""), "snapshots": snaps, "tests": [{"i": t["i"], "revision": t.get("revision"), "tree_sha256": t["tree_sha256"],
                "results": t["results"]} for t in tests], "sanitised": True,
                "reconstruct": "python -m blackbox capture reconstruct <this folder> --store runs/capture.rl"}
    (out / "MANIFEST.json").write_text(json.dumps(manifest, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    manifest["files"] = {p.relative_to(out).as_posix(): _sha_file(p) for p in sorted(out.rglob("*")) if p.is_file() and p.name != "MANIFEST.json"}
    (out / "MANIFEST.json").write_text(json.dumps(manifest, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    return manifest


def verify_files(bundle: Path) -> list[str]:
    """Problems found re-hashing the bundle (empty = intact)."""
    m = json.loads((bundle / "MANIFEST.json").read_text(encoding="utf-8"))
    problems = []
    for name, digest in m.get("files", {}).items():
        p = bundle / name
        if not p.exists():
            problems.append(f"missing {name}")
        elif _sha_file(p) != digest:
            problems.append(f"{name} was modified")
    for name, digest in m.get("snapshots", {}).items():
        p = bundle / "snapshots" / name
        if p.exists() and capture.sha(p.read_text(encoding="utf-8")) != digest:
            problems.append(f"snapshot {name} does not match its recorded hash")
    return problems


def reconstruct(bundle: Path, store: Path, run: str = "capture") -> dict:
    """Re-import the captured tool actions, assess every edit, and check every recorded result hash against the snapshots."""
    from blackbox.store import open_store
    from blackbox.trace import hazards
    from blackbox.trace.ingest import import_document

    problems = verify_files(bundle)
    if problems:
        raise ValueError("the bundle does not verify: " + "; ".join(problems))
    log = capture.read_log(bundle / "capture.jsonl")
    for rec in log:                                         # every edit's recorded result hash must be the hash of its snapshot
        if rec["kind"] == "edit" and rec.get("ok") and capture.sha(rec["content"]) != rec["result"]["sha256"]:
            raise ValueError(f"edit #{rec['i']}: the content does not match its recorded result hash")
    summary = import_document(capture.to_edits(log), run, store, idempotent=True)
    conn = open_store(store)
    try:
        found = hazards.find(conn, run)
        conn.autocommit = False
        try:
            hazards.materialise(conn, run, found)
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.autocommit = True
    finally:
        conn.close()
    return {"run": run, "imported": summary["imported"], "events": summary["events"], "head_hash": summary["head_hash"], "coverage": found["coverage"],
            "clobbered": found["clobbered"], "assessments": [{k: a[k] for k in ("write_seq", "writer", "path", "freshness", "effect", "end_state", "verdict", "reasons")}
                                                             for a in found["assessments"]]}
