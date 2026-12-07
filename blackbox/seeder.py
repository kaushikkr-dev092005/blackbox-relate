"""Build the structural code graph (seq 0) for a target project into a Relate store.

Files, symbols and CALLS edges come from the AST. COVERS edges come from real per-test
coverage (coverage.py contexts, one per pytest node id), mapped from lines to symbols.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from blackbox import astgraph
from blackbox.incidents import seed_incidents
from blackbox.schema import SCHEMA_VERSION, ensure_schema, ensure_vector_indexes
from blackbox.store import open_store, scalar

REPO_ROOT = Path(__file__).resolve().parents[1]


class CoverageFailed(RuntimeError):
    pass


def collect_coverage(target: Path, package: str = "ledger", timeout: float = 300.0) -> dict:
    """Run the target's tests under coverage with a context per test (subprocess)."""
    with tempfile.TemporaryDirectory(prefix="bbx-cov-") as tmp:
        out = Path(tmp) / "cov.json"
        env = dict(os.environ)
        env["PYTHONPATH"] = os.pathsep.join([str(REPO_ROOT), env.get("PYTHONPATH", "")]).rstrip(os.pathsep)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        proc = subprocess.run([sys.executable, "-m", "blackbox._covrun", str(target), str(out), package],
                              capture_output=True, text=True, env=env, timeout=timeout)
        if not out.exists():
            raise CoverageFailed(f"coverage run produced no data:\n{proc.stdout}\n{proc.stderr}")
        return json.loads(out.read_text(encoding="utf-8"))


def map_coverage(graph: astgraph.CodeGraph, cov: dict) -> dict[str, set[str]]:
    """nodeid -> symbol ids whose body lines were executed while that test ran."""
    per_file: dict[str, list[astgraph.SymbolInfo]] = {}
    for s in graph.symbols:
        per_file.setdefault(s.file, []).append(s)
    result: dict[str, set[str]] = {}
    for nodeid, files in cov["covered"].items():
        hit: set[str] = set()
        for rel, lines in files.items():
            candidates = per_file.get(rel, [])
            for line in lines:
                inner = [s for s in candidates if s.line_start < line <= s.line_end]
                if inner:  # innermost = smallest span; a method beats its class
                    hit.add(min(inner, key=lambda s: s.line_end - s.line_start).id)
        result[nodeid] = hit
    return result


def _batches(items: list, size: int = 500):
    for i in range(0, len(items), size):
        yield items[i:i + size]


def seed_store(target: Path | str, store_path: Path | str, package: str = "ledger",
               use_coverage: bool = True) -> dict:
    """Create the seq-0 code graph. Returns a summary dict (also stored on the Meta node)."""
    target = Path(target).resolve()
    graph = astgraph.build_code_graph(target, package)
    cov = collect_coverage(target, package) if use_coverage else {"tests": {}, "covered": {}}
    covers = map_coverage(graph, cov)
    tests = sorted(cov["tests"])
    method = "coverage.py dynamic contexts (one per pytest node id), lines mapped to innermost symbol"

    conn = open_store(store_path)
    try:
        if scalar(conn, "MATCH (n) RETURN count(n) AS c"):
            raise RuntimeError(f"store {store_path} is not empty; seed into a fresh store")
        ensure_schema(conn)
        ensure_vector_indexes(conn)
        conn.autocommit = False
        files = [{"id": f, "path": f, "seq": 0} for f in graph.files]
        syms = [{"id": s.id, "qname": s.qname, "kind": s.kind, "signature": s.signature, "file": s.file,
                 "line_start": s.line_start, "line_end": s.line_end, "body_hash": s.body_hash, "seq": 0}
                for s in graph.symbols]
        contains = [{"f": s.file, "s": s.id} for s in graph.symbols]
        calls = [{"a": a, "b": b, "count": v["count"], "resolution": v["resolution"]}
                 for (a, b), v in sorted(graph.calls.items())]
        testcases = [{"id": t, "nodeid": t, "name": t.split("::")[-1], "seq": 0,
                      "outcome_at_seed": cov["tests"][t]} for t in tests]
        cover_rows = [{"t": t, "s": s} for t in tests for s in sorted(covers.get(t, ()))]

        for b in _batches(files):
            conn.execute("UNWIND $r AS r CREATE (:File {id: r.id, path: r.path, seq: r.seq})", {"r": b})
        for b in _batches(syms):
            conn.execute(
                "UNWIND $r AS r CREATE (:Symbol {id: r.id, qname: r.qname, kind: r.kind, signature: r.signature, "
                "file: r.file, line_start: r.line_start, line_end: r.line_end, body_hash: r.body_hash, seq: r.seq})",
                {"r": b})
        for b in _batches(contains):
            conn.execute("UNWIND $r AS r MATCH (f:File {id: r.f}), (s:Symbol {id: r.s}) "
                         "CREATE (f)-[:CONTAINS {seq: 0}]->(s)", {"r": b})
        for b in _batches(calls):
            conn.execute("UNWIND $r AS r MATCH (a:Symbol {id: r.a}), (b:Symbol {id: r.b}) "
                         "CREATE (a)-[:CALLS {seq: 0, count: r.count, resolution: r.resolution}]->(b)", {"r": b})
        for b in _batches(testcases):
            conn.execute("UNWIND $r AS r CREATE (:TestCase {id: r.id, nodeid: r.nodeid, name: r.name, "
                         "seq: r.seq, outcome_at_seed: r.outcome_at_seed})", {"r": b})
        for b in _batches(cover_rows):
            conn.execute("UNWIND $r AS r MATCH (t:TestCase {id: r.t}), (s:Symbol {id: r.s}) "
                         "CREATE (t)-[:COVERS {seq: 0}]->(s)", {"r": b})
        n_incidents = seed_incidents(conn)
        summary = {
            "schema_version": SCHEMA_VERSION, "target": target.name, "package": package,
            "files": len(files), "symbols": len(syms), "calls": len(calls), "tests": len(testcases),
            "covers": len(cover_rows), "incidents": n_incidents, "external_calls": graph.external_calls,
            "unresolved_calls": graph.unresolved_calls,
            "call_resolution": astgraph.resolution_histogram(graph),
            "coverage_method": method if use_coverage else "none",
            "failing_at_seed": sum(1 for o in cov["tests"].values() if o != "passed"),
            "analysis": "python-ast",
        }
        meta = dict(summary)
        meta["call_resolution"] = json.dumps(summary["call_resolution"], sort_keys=True)
        conn.execute("CREATE (:Meta {id: 'seed'}) ", {})
        conn.execute("MATCH (m:Meta {id: 'seed'}) SET m += $p, m.seq = 0", {"p": meta})
        conn.commit()
        conn.autocommit = True
    finally:
        conn.close()
    return summary
