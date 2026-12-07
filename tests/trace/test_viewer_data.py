"""The committed viewer data (viewer/data) must be the committed trace store, exported by scripts/export_viewer_data.py."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from blackbox.export import checksum, counts, read_graph
from blackbox.store import open_store

ROOT = Path(__file__).resolve().parents[2]
STORE = ROOT / "stores" / "trace.rl"
DATA = ROOT / "viewer" / "data"


def manifest() -> dict:
    return json.loads((DATA / "MANIFEST.json").read_text(encoding="utf-8"))


def test_manifest_names_the_committed_store_by_hash():
    assert manifest()["source_sha256"] == hashlib.sha256(STORE.read_bytes()).hexdigest(), \
        "stores/trace.rl changed: run python scripts/export_viewer_data.py"


def test_native_files_match_their_recorded_hashes():
    for name, digest in manifest()["native_sha256"].items():
        assert hashlib.sha256((DATA / "native" / name).read_bytes()).hexdigest() == digest, name


def test_plain_json_is_the_graph_in_the_store():
    conn = open_store(STORE, read_only=True)
    try:
        graph = read_graph(conn)
    finally:
        conn.close()
    doc = json.loads((DATA / "trace.graph.json").read_text(encoding="utf-8"))
    assert doc["checksum"] == checksum(graph) == manifest()["plain"]["checksum"]
    assert doc["counts"] == counts(graph)


def test_native_graph_has_the_same_node_count_as_the_store():
    graph = json.loads((DATA / "native" / "graph.json").read_text(encoding="utf-8"))
    nodes = graph.get("nodes") if isinstance(graph, dict) else None
    assert nodes is not None and len(nodes) == manifest()["plain"]["counts"]
