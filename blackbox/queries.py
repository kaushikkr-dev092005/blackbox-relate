"""Cypher used by the gateway (and later the preset queries Q1-Q5). Every statement here ran against Relate 1.5.0."""
from __future__ import annotations

MIN_SIMILARITY = 0.6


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


# ----------------------------------------------------------------------------------------------
# Presets Q1-Q5. These exact statements are what the README shows, the CLI and `verify` run, and the
# viewer loads (viewer/public/queries.json is generated from this list). Parameters are `$name`.
# ----------------------------------------------------------------------------------------------

Q1 = """\
MATCH p = (s:Symbol {id: $id})-[:CALLS]-{0,3}(n:Symbol)
WITH n, min(length(p)) AS hops
OPTIONAL MATCH (t:TestCase)-[:COVERS]->(n)
OPTIONAL MATCH (i:Invariant {active: true})-[:PROTECTS]->(n)
RETURN n.id AS symbol, hops, collect(DISTINCT t.nodeid) AS tests, collect(DISTINCT i.id) AS invariants
ORDER BY hops, symbol"""

Q2 = """\
MATCH (a:Agent {id: $agent_a})-[:EXECUTED]->(ed:Step)-[m:MODIFIED]->(s:Symbol)
WHERE m.seq > $head - $n
MATCH (tf:TestFailure)-[:FAILURE_OF]->(t:TestCase)-[:COVERS]->(c:Symbol)
MATCH pt = (c)-[:CALLS]-{0,3}(s)
WITH a, ed, s, t, min(length(pt)) AS test_hops
MATCH (b:Agent {id: $agent_b})-[:EXECUTED]->(lk:Step)-[:LOCKED]->(i:Invariant)-[:PROTECTS]->(p:Symbol)
MATCH pi = (s)-[:CALLS]-{0,3}(p)
WITH a, ed, s, t, test_hops, b, lk, i, p, min(length(pi)) AS inv_hops
RETURN a.id AS modified_by, ed.seq AS edit_seq, s.id AS symbol, t.id AS failing_test, test_hops,
       b.id AS locked_by, lk.seq AS lock_seq, i.id AS invariant, p.id AS protected, inv_hops
ORDER BY edit_seq, failing_test, invariant"""

Q3 = """\
MATCH p = (ed:Step)-[:MODIFIED]->(s:Symbol)<-[:COVERS]-(t:TestCase)<-[:FAILURE_OF]-(tf:TestFailure {id: $failure})<-[:EXPLAINS]-(rc:RootCause)
WITH p, ed, rc ORDER BY rc.confidence DESC, ed.seq LIMIT 1
MATCH (v:Step)-[:RAN]->(tr:TestRun) WHERE tr.failed = 0 AND tr.seq > ed.seq
WITH p, ed, v, tr ORDER BY tr.seq DESC LIMIT 1
OPTIONAL MATCH (rj:Step {action: 'propose_edit', outcome: 'rejected'})-[:BLOCKED_BY]->(i:Invariant) WHERE rj.seq < ed.seq
RETURN [x IN nodes(p) | x.id] AS path_nodes, [r IN relationships(p) | type(r)] AS path_rels, length(p) AS path_length,
       v.id AS green_step, tr.id AS green_run, collect(DISTINCT rj.id) AS rejected_steps,
       collect(DISTINCT i.id) AS blocking_invariants"""

Q4 = """\
MATCH (tf:TestFailure {id: $failure})
MATCH (h:HistoricalIncident)
SEARCH h IN (VECTOR INDEX incident_embedding FOR tf.stack_embedding LIMIT $k) SCORE AS score
OPTIONAL MATCH (tf)-[:FAILURE_OF]->(:TestCase)-[:COVERS]->(s:Symbol) WHERE s.kind = h.symbol_kind
RETURN h.id AS incident, h.title AS title, round(score, 3) AS score, h.fix_summary AS fix,
       h.synthetic AS synthetic, count(DISTINCT s) AS same_kind_symbols
ORDER BY score DESC"""

Q4_TEXT = """\
MATCH (h:HistoricalIncident)
SEARCH h IN (VECTOR INDEX incident_embedding FOR $q LIMIT $k) SCORE AS score
RETURN h.id AS incident, h.title AS title, round(score, 3) AS score, h.fix_summary AS fix, h.synthetic AS synthetic
ORDER BY score DESC"""

Q5 = """\
MATCH (a1:Agent)-[:EXECUTED]->(s1:Step)-[:PROPOSED]->(x:Symbol)
MATCH (a2:Agent)-[:EXECUTED]->(s2:Step)-[:LOCKED|MODIFIED|PROPOSED]->(z)
WHERE a1.id <> a2.id AND s1.seq > s2.seq AND s1.seq - s2.seq <= $window
OPTIONAL MATCH (z:Invariant)-[:PROTECTS]->(y0:Symbol)
WITH a1, s1, x, a2, s2, coalesce(y0, z) AS y
WHERE y:Symbol
MATCH p = (x)-[:CALLS]-{0,3}(y)
WITH a1, s1, x, a2, s2, y, min(length(p)) AS hops
RETURN s1.seq AS later_seq, a1.id AS later_agent, s1.outcome AS later_outcome, x.id AS proposed_symbol,
       s2.seq AS earlier_seq, a2.id AS earlier_agent, s2.action AS earlier_action, y.id AS conflicting_symbol, hops
ORDER BY later_seq, earlier_seq"""

PRESETS = {
    "Q1": {"title": "Blast radius", "cypher": Q1,
           "about": "Symbols within 3 call hops of a symbol (either direction), with the tests that cover them and the active invariants protecting them.",
           "params": {"id": "ledger.money.round_money"}},
    "Q2": {"title": "Cross-agent: modified near a failing test, inside another agent's invariant", "cypher": Q2,
           "about": "Symbols modified by agent A in the last N seqs that sit within 3 call hops of a failing test and inside an invariant locked by agent B. Traversal and agent provenance in one statement; vector search cannot express it.",
           "params": {"agent_a": "patcher", "agent_b": "investigator", "n": 20, "head": "$head"}},
    "Q3": {"title": "Root-cause chain", "cypher": Q3,
           "about": "From a failure: the root cause that explains it, the test, the symbol, the accepted edit that touched it, the rejection that preceded the edit, and the final green run. path_nodes is the path to highlight.",
           "params": {"failure": "$failure"}},
    "Q4": {"title": "Hybrid recall for a failure", "cypher": Q4,
           "about": "Top-k historical incidents (SYNTHETIC seed data) nearest to a failure's stack embedding by index-backed SEARCH, then a traversal from the failure to the symbols its test covers that have the same kind as the incident's fix target.",
           "params": {"failure": "$failure", "k": 3}},
    "Q4t": {"title": "Hybrid recall for typed text", "cypher": Q4_TEXT,
            "about": "Same index, query vector embedded from typed text (the viewer uses the identical JavaScript embedding).",
            "params": {"q": "$embed:half cent rounding assertion", "k": 3}},
    "Q5": {"title": "Conflict audit", "cypher": Q5,
           "about": "Pairs of steps by different agents where a later edit proposal lands within 3 call hops of a symbol another agent earlier modified, proposed or locked, inside a seq window.",
           "params": {"window": 10}},
}


def fill_params(conn, preset_id: str, overrides: dict | None = None) -> dict:
    """Resolve the `$head`, `$failure` and `$embed:` placeholders against a store."""
    params = dict(PRESETS[preset_id]["params"])
    params.update(overrides or {})
    for key, value in list(params.items()):
        if value == "$head":
            params[key] = conn.execute("MATCH (s:Step) RETURN coalesce(max(s.seq), 0) AS m").single()["m"]
        elif value == "$failure":
            row = conn.execute("MATCH (tf:TestFailure) RETURN tf.id AS id ORDER BY id LIMIT 1").single()
            params[key] = row["id"] if row else None
        elif isinstance(value, str) and value.startswith("$embed:"):
            from blackbox.embedding import embed
            params[key] = embed(value[len("$embed:"):])
    return params


def run_preset(conn, preset_id: str, overrides: dict | None = None) -> list[dict]:
    params = fill_params(conn, preset_id, overrides)
    return [r.data() for r in conn.execute(PRESETS[preset_id]["cypher"], params).fetchall()]