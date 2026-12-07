"""Export a store to `*.graph.json` and replay that JSON into any Relate store.

The JSON is the interchange format for the browser viewer, which replays it into an in-memory
`RelateDb` (raw `.rl` files cannot be loaded in the browser; see docs/SPIKES.md S5).

Format `blackbox-graph/1`:
  {"format", "schema_version", "counts", "checksum",
   "nodes": [{"label", "id", "props": {...}}],
   "relationships": [{"type", "from": [label, id], "to": [label, id], "props": {...}}]}
Vector properties are written as {"$vector": [...floats...]}; everything else is plain JSON.
Endpoints are (label, id) pairs because ids are unique per label, not globally.
"""
from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from pathlib import Path

from blackbox.schema import EMBED_DIM, SCHEMA_VERSION, ensure_vector_indexes
from blackbox.store import open_store

FORMAT = "blackbox-graph/1"


def _prop(value):
    if hasattr(value, "coordinate_type") and hasattr(value, "values"):
        return {"$vector": [float(x) for x in value.values]}
    if isinstance(value, (list, tuple)):
        return [_prop(v) for v in value]
    return value


def _props(raw: dict) -> dict:
    return {k: _prop(v) for k, v in raw.items() if v is not None}


def read_graph(conn) -> dict:
    """Read every node and relationship of a store into the interchange structure."""
    nodes = []
    for row in conn.execute("MATCH (n) RETURN labels(n) AS labels, n AS n").fetchall():
        d = row.data()
        props = _props(d["n"])
        nodes.append({"label": d["labels"][0], "id": props["id"], "props": {k: v for k, v in props.items() if k != "id"}})
    rels = []
    for row in conn.execute(
            "MATCH (a)-[r]->(b) RETURN type(r) AS type, labels(a)[0] AS al, a.id AS aid, labels(b)[0] AS bl, "
            "b.id AS bid, properties(r) AS props").fetchall():
        d = row.data()
        rels.append({"type": d["type"], "from": [d["al"], d["aid"]], "to": [d["bl"], d["bid"]],
                     "props": _props(d["props"] or {})})
    nodes.sort(key=lambda n: (n["label"], str(n["id"])))
    rels.sort(key=lambda r: (r["type"], r["from"], r["to"], json.dumps(r["props"], sort_keys=True)))
    return {"nodes": nodes, "relationships": rels}


def counts(graph: dict) -> dict:
    by_label: dict[str, int] = defaultdict(int)
    by_type: dict[str, int] = defaultdict(int)
    for n in graph["nodes"]:
        by_label[n["label"]] += 1
    for r in graph["relationships"]:
        by_type[r["type"]] += 1
    return {"nodes": len(graph["nodes"]), "relationships": len(graph["relationships"]),
            "by_label": dict(sorted(by_label.items())), "by_type": dict(sorted(by_type.items()))}


def checksum(graph: dict) -> str:
    """SHA-256 over a canonical, order-independent rendering of every node and relationship."""
    lines = []
    for n in graph["nodes"]:
        lines.append("N|%s|%s|%s" % (n["label"], n["id"], json.dumps(n["props"], sort_keys=True, separators=(",", ":"))))
    for r in graph["relationships"]:
        lines.append("R|%s|%s|%s|%s|%s|%s" % (r["type"], r["from"][0], r["from"][1], r["to"][0], r["to"][1],
                                              json.dumps(r["props"], sort_keys=True, separators=(",", ":"))))
    return hashlib.sha256("\n".join(sorted(lines)).encode("utf-8")).hexdigest()


def export_graph_json(store: str | Path, out: str | Path) -> dict:
    conn = open_store(store, read_only=True)
    try:
        graph = read_graph(conn)
    finally:
        conn.close()
    doc = {"format": FORMAT, "schema_version": SCHEMA_VERSION, "embedding_dim": EMBED_DIM,
           "counts": counts(graph), "checksum": checksum(graph), **graph}
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    Path(out).write_text(json.dumps(doc, separators=(",", ":"), ensure_ascii=False), encoding="utf-8")
    return doc


def _q(name: str) -> str:
    return "`" + name.replace("`", "``") + "`"


def replay_graph_json(doc: dict, conn, batch: int = 500) -> None:
    """Rebuild a graph into `conn` with batched UNWIND statements (labels and types cannot be parameters)."""
    if doc.get("format") != FORMAT:
        raise ValueError(f"unsupported graph format {doc.get('format')!r}")
    groups: dict[tuple, list[dict]] = defaultdict(list)
    for n in doc["nodes"]:
        scalars = sorted(k for k, v in n["props"].items() if not (isinstance(v, dict) and "$vector" in v))
        vectors = sorted(k for k, v in n["props"].items() if isinstance(v, dict) and "$vector" in v)
        row = {"id": n["id"], **{k: n["props"][k] for k in scalars}, **{k: n["props"][k]["$vector"] for k in vectors}}
        groups[(n["label"], tuple(scalars), tuple(vectors))].append(row)
    for (label, scalars, vectors), rows in groups.items():
        parts = ["id: r.id"] + [f"{_q(k)}: r.{_q(k)}" for k in scalars]
        parts += [f"{_q(k)}: vector(r.{_q(k)}, {EMBED_DIM}, FLOAT32)" for k in vectors]
        stmt = f"UNWIND $rows AS r CREATE (:{_q(label)} {{{', '.join(parts)}}})"
        for i in range(0, len(rows), batch):
            conn.execute(stmt, {"rows": rows[i:i + batch]})
    rgroups: dict[tuple, list[dict]] = defaultdict(list)
    for r in doc["relationships"]:
        keys = tuple(sorted(r["props"]))
        rgroups[(r["type"], r["from"][0], r["to"][0], keys)].append(
            {"a": r["from"][1], "b": r["to"][1], **{k: r["props"][k] for k in keys}})
    for (rtype, fl, tl, keys), rows in rgroups.items():
        props = ", ".join(f"{_q(k)}: r.{_q(k)}" for k in keys)
        stmt = (f"UNWIND $rows AS r MATCH (a:{_q(fl)} {{id: r.a}}), (b:{_q(tl)} {{id: r.b}}) "
                f"CREATE (a)-[:{_q(rtype)}{' {' + props + '}' if props else ''}]->(b)")
        for i in range(0, len(rows), batch):
            conn.execute(stmt, {"rows": rows[i:i + batch]})
    ensure_vector_indexes(conn)  # so SEARCH (Q4) works on the replayed graph


def replay_check(store: str | Path) -> dict:
    """Export a store, replay the JSON into :memory:, and compare counts and checksum."""
    import tempfile
    with tempfile.TemporaryDirectory(prefix="bbx-replay-") as tmp:
        doc = export_graph_json(store, Path(tmp) / "g.json")
        doc = json.loads((Path(tmp) / "g.json").read_text(encoding="utf-8"))
    mem = open_store(":memory:")
    try:
        replay_graph_json(doc, mem)
        again = read_graph(mem)
    finally:
        mem.close()
    return {"counts_equal": counts(again) == doc["counts"], "checksum_equal": checksum(again) == doc["checksum"],
            "counts": doc["counts"], "checksum": doc["checksum"]}
