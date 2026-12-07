"""Cypher used by the gateway (and later the preset queries Q1-Q5). Every statement here ran against Relate 1.5.0."""
from __future__ import annotations

MIN_SIMILARITY = 0.55


def q1_blast_radius(hops: int) -> str:
    """Q1: symbols within `hops` CALLS hops (either direction), with covering tests and active invariants."""
    return (
        f"MATCH p = (s:Symbol {{id: $id}})-[:CALLS]-{{0,{int(hops)}}}(n:Symbol) "
        "WITH n, min(length(p)) AS hops "
        "OPTIONAL MATCH (t:TestCase)-[:COVERS]->(n) "
        "OPTIONAL MATCH (i:Invariant {active: true})-[:PROTECTS]->(n) "
        "RETURN n.id AS symbol, hops, collect(DISTINCT t.nodeid) AS tests, collect(DISTINCT i.id) AS invariants "
        "ORDER BY hops, symbol"
    )


def blast_radius(conn, symbol_id: str, hops: int) -> dict:
    rows = [r.data() for r in conn.execute(q1_blast_radius(hops), {"id": symbol_id}).fetchall()]
    return {"symbol": symbol_id, "hops": hops, "symbols": rows,
            "tests": sorted({t for r in rows for t in r["tests"]}),
            "invariants": sorted({i for r in rows for i in r["invariants"]})}


def _invariants_in_radius(conn, symbol_id: str, hops: int) -> list[dict]:
    cypher = (
        f"MATCH p = (s:Symbol {{id: $id}})-[:CALLS]-{{0,{int(hops)}}}(n:Symbol) "
        "WITH n, min(length(p)) AS hops "
        "MATCH (i:Invariant {active: true})-[:PROTECTS]->(n) "
        "RETURN i.id AS id, i.test_nodeid AS test_nodeid, i.statement AS statement, i.locked_by AS locked_by, "
        "i.seq AS locked_seq, n.id AS symbol, hops ORDER BY hops, id"
    )
    return [r.data() for r in conn.execute(cypher, {"id": symbol_id}).fetchall()]


def call_chain(conn, a: str, b: str) -> list[str]:
    """Shortest undirected CALLS chain a..b, as text steps 'x -> y' or 'x <- y' (arrow = call direction)."""
    if a == b:
        return [a]
    row = conn.execute(
        "MATCH p = ANY SHORTEST (s:Symbol {id: $a})-[:CALLS]-+(n:Symbol {id: $b}) "
        "RETURN [x IN nodes(p) | x.id] AS ids, [r IN relationships(p) | startNode(r).id] AS starts",
        {"a": a, "b": b}).single()
    if row is None:
        return [a, b]
    d = row.data()
    return d["ids"]


def chain_text(conn, ids: list[str]) -> str:
    if len(ids) == 1:
        return ids[0]
    rows = conn.execute(
        "UNWIND range(0, size($ids) - 2) AS i "
        "MATCH (x:Symbol {id: $ids[i]}), (y:Symbol {id: $ids[i + 1]}) "
        "RETURN i AS i, EXISTS { (x)-[:CALLS]->(y) } AS forward ORDER BY i", {"ids": ids}).fetchall()
    out = ids[0]
    for r, nxt in zip(rows, ids[1:]):
        out += (" calls " if r.data()["forward"] else " is called by ") + nxt
    return out


def guard_plan(conn, symbol_id: str, hops: int) -> dict:
    invariants = _invariants_in_radius(conn, symbol_id, hops)
    for inv in invariants:
        inv["chain"] = call_chain(conn, symbol_id, inv["symbol"])
        inv["chain_text"] = chain_text(conn, inv["chain"])
    covering = [r.data()["t"] for r in conn.execute(
        "MATCH (t:TestCase)-[:COVERS]->(:Symbol {id: $id}) RETURN t.nodeid AS t", {"id": symbol_id}).fetchall()]
    selected = sorted(set(covering) | {i["test_nodeid"] for i in invariants})
    return {"invariants": invariants, "covering_tests": sorted(covering), "selected_tests": selected}


def explain_breach(b: dict) -> str:
    hops = b["hops"]
    return (
        f"  Invariant {b['id']} (locked by {b['locked_by']} at seq {b['locked_seq']}): {b['statement']}\n"
        f"    graph path ({hops} call hop{'s' if hops != 1 else ''}): {b['chain_text']}  [protected: {b['symbol']}]\n"
        f"    failing test: {b['test_nodeid']}\n"
        f"    test output : {b.get('failure', 'test failed')}"
    )


def similar_incidents(conn, query_vector: list[float], k: int) -> dict:
    """Q4 (simple form): top-k HistoricalIncident by vector similarity, with its fix summary."""
    rows = [r.data() for r in conn.execute(
        "MATCH (h:HistoricalIncident) "
        "SEARCH h IN (VECTOR INDEX incident_embedding FOR $q LIMIT $k) SCORE AS score "
        "RETURN h.id AS id, h.title AS title, h.fix_summary AS fix_summary, h.synthetic AS synthetic, "
        "round(score, 4) AS score ORDER BY score DESC", {"q": query_vector, "k": k}).fetchall()]
    return {"incidents": rows, "note": "HistoricalIncident rows are synthetic seed data"}


def link_similar_incidents(conn, failure_ids: list[str], seq: int, k: int = 2) -> int:
    """Write (TestFailure)-[:SIMILAR_TO {score}]->(HistoricalIncident) for the nearest incidents."""
    made = 0
    for fid in failure_ids:
        cur = conn.execute(
            "MATCH (tf:TestFailure {id: $fid}) MATCH (h:HistoricalIncident) "
            "SEARCH h IN (VECTOR INDEX incident_embedding FOR tf.stack_embedding LIMIT $k) SCORE AS score "
            "WHERE score >= $min "
            "CREATE (tf)-[:SIMILAR_TO {seq: $seq, score: score}]->(h) RETURN count(h) AS c",
            {"fid": fid, "k": k, "min": MIN_SIMILARITY, "seq": seq})
        made += cur.single()["c"]
    return made
