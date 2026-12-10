"""Export the committed trace store for the browser viewer.

Two forms, both derived from stores/trace.rl by Relate itself:

  viewer/data/native/{graph.json, manifest.json, schema.cypher}
      `relate clone --to-snapshot-format json`: a NATIVE Relate store in the JSON codec. The viewer writes these three files into
      the slots of an OPFS store and opens it with RelateDb.open, so the browser runs Cypher against the real store, not a copy
      rebuilt from rows (docs/RELATE_NOTES.md section 6). This relies on the OPFS layout of @relate/relate-wasm 1.5.0.
  viewer/data/trace.graph.json
      the same graph as a plain node/relationship list, replayed with UNWIND when the native route is unavailable.
      The UI says which one is in use.

Run: python scripts/export_viewer_data.py            (needs the relate CLI)
Checked by tests/trace/test_viewer_data.py so the committed files cannot drift from the store.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from blackbox import relatecli  # noqa: E402
from blackbox.export import FORMAT, checksum, counts, read_graph  # noqa: E402
from blackbox.store import open_store  # noqa: E402
from blackbox import impact  # noqa: E402
from blackbox.trace import fullrerun, incident, questions  # noqa: E402

STORE = ROOT / "stores" / "trace.rl"
OUT = ROOT / "viewer" / "data"


def native(out: Path) -> dict:
    exe = relatecli.find_relate()
    if not exe:
        raise SystemExit(relatecli.INSTALL_HELP)
    with tempfile.TemporaryDirectory(prefix="bbx-native-") as tmp:
        dest = Path(tmp) / "clone"
        proc = subprocess.run([exe, "clone", "--to-snapshot-format", "json", str(STORE), str(dest)], capture_output=True, text=True, env=relatecli.env())
        if proc.returncode != 0:
            raise SystemExit(f"relate clone failed: {proc.stdout}{proc.stderr}")
        target = out / "native"
        if target.exists():
            shutil.rmtree(target)
        target.mkdir(parents=True)
        for src, name in ((dest / "graph.json", "graph.json"), (dest / "manifest.json", "manifest.json"),
                          (dest / ".relate" / "schema" / "schema.cypher", "schema.cypher")):
            data = src.read_bytes().replace(b"\r\n", b"\n")
            (target / name).write_bytes(data)
    return {name: hashlib.sha256((out / "native" / name).read_bytes()).hexdigest() for name in ("graph.json", "manifest.json", "schema.cypher")}


def plain(out: Path) -> dict:
    conn = open_store(STORE, read_only=True)
    try:
        graph = read_graph(conn)
    finally:
        conn.close()
    doc = {"format": FORMAT, "source": "stores/trace.rl", "counts": counts(graph), "checksum": checksum(graph), **graph}
    (out / "trace.graph.json").write_text(json.dumps(doc, separators=(",", ":"), ensure_ascii=False), encoding="utf-8", newline="\n")
    return {"counts": doc["counts"]["nodes"], "relationships": doc["counts"]["relationships"], "checksum": doc["checksum"]}


def ask(out: Path) -> str:
    """The canned "Ask the graph" questions, exactly as the Python tests run them."""
    text = json.dumps({"questions": questions.QUESTIONS, "cones": questions.CONES, "diffs": questions.DIFFS, "base_run": questions.BASE_RUN}, indent=1, ensure_ascii=False) + "\n"
    (out / "questions.json").write_text(text, encoding="utf-8", newline="\n")
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def incident_data(out: Path) -> str:
    """The incident view's definitions and queries (one source: blackbox/trace/incident.py) and the PRECOMPUTED full-rerun comparison.

    The comparison re-executes every decision from scratch next to its incremental replay, so it needs the real scenario and `pytest`.
    The page labels it precomputed and shows the command that recomputes it."""
    conn = open_store(STORE, read_only=True)
    try:
        full = [fullrerun.compare(conn, c) for c in incident.CHOICES if c["replay"]]
    finally:
        conn.close()
    doc = {"run": incident.RUN, "choices": incident.CHOICES, "controls": incident.CONTROLS, "queries": incident.QUERIES,
           "reproduce": "python -m blackbox reproduce {id}", "full_rerun": full}
    text = json.dumps(doc, indent=1, ensure_ascii=False) + "\n"
    (out / "incident.json").write_text(text, encoding="utf-8", newline="\n")
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


IMPACT_QUERIES = ["ledger.money.round_money", "ledger.tax.tax_amount", "ledger/lineitem.py", "ledger.report.revenue_summary"]


def impact_data(out: Path) -> str:
    """Impact answers for a few symbols of the demo target, with measured coverage from the guard recording. Static, so labelled precomputed."""
    conn = open_store(ROOT / "stores" / "demo-flight.rl", read_only=True)
    try:
        index = impact.Index(ROOT / "demo-target", "ledger", conn)
        results = []
        for q in IMPACT_QUERIES:
            r = index.impact(q)
            r["command"] = f"python -m blackbox impact {q} --store stores/demo-flight.rl"
            results.append(r)
    finally:
        conn.close()
    text = json.dumps({"target": "demo-target", "coverage": "stores/demo-flight.rl", "results": results}, indent=1, ensure_ascii=False) + "\n"
    (out / "impact.json").write_text(text, encoding="utf-8", newline="\n")
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    hashes = native(OUT)
    info = plain(OUT)
    qhash = ask(OUT)
    ihash = incident_data(OUT)
    xhash = impact_data(OUT)
    manifest = {"source": "stores/trace.rl", "source_sha256": hashlib.sha256(STORE.read_bytes()).hexdigest(), "native_sha256": hashes,
                "plain": info, "questions_sha256": qhash, "incident_sha256": ihash, "impact_sha256": xhash, "relate_wasm": "1.5.0"}
    (OUT / "MANIFEST.json").write_text(json.dumps(manifest, indent=1) + "\n", encoding="utf-8", newline="\n")
    print(f"wrote {OUT.relative_to(ROOT)}: native store ({sum((OUT / 'native' / n).stat().st_size for n in hashes) // 1024} KB), "
          f"trace.graph.json, questions.json, MANIFEST.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
