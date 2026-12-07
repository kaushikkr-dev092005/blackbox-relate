"""Phase 1 acceptance: per-type counts of the trace store, by Cypher, compared with what the engine produced."""
from __future__ import annotations

NODE_COUNTS = "MATCH (n) WHERE n.run = $run OR (n:Run AND n.id = $run) RETURN labels(n)[0] AS label, count(n) AS n ORDER BY label"
EDGE_COUNTS = ("MATCH (a)-[r]->(b) WHERE (a.run = $run OR a.id STARTS WITH $prefix) "
               "RETURN type(r) AS type, count(r) AS n ORDER BY type")
RULE_COUNTS = ("MATCH (a:Event {run: $run})-[d:DERIVED_FROM]->(:Event) RETURN d.rule AS rule, count(d) AS n ORDER BY rule")


def run_counts(conn, run: str) -> dict:
    nodes = {r["label"]: r["n"] for r in (x.data() for x in conn.execute(NODE_COUNTS, {"run": run}).fetchall())}
    # Agent, File, Test ids are prefixed with the run id and carry no `run` property for Agent
    nodes["Agent"] = conn.execute("MATCH (a:Agent) WHERE a.id STARTS WITH $p RETURN count(a) AS n", {"p": run + ":"}).single()["n"]
    edges = {r["type"]: r["n"] for r in (x.data() for x in conn.execute(
        "MATCH (a:Event {run: $run})-[r]->() RETURN type(r) AS type, count(r) AS n "
        "UNION ALL MATCH (r0:Run {id: $run})-[r]->() RETURN type(r) AS type, count(r) AS n "
        "UNION ALL MATCH (:Agent)-[r:PERFORMED]->(e:Event {run: $run}) RETURN type(r) AS type, count(r) AS n "
        "UNION ALL MATCH (f:File {run: $run})-[r:HAS_VERSION]->() RETURN type(r) AS type, count(r) AS n "
        "UNION ALL MATCH (v:FileVersion {run: $run})-[r:SUPERSEDES]->() RETURN type(r) AS type, count(r) AS n", {"run": run}).fetchall())}
    rules = {r["rule"]: r["n"] for r in (x.data() for x in conn.execute(RULE_COUNTS, {"run": run}).fetchall())}
    return {"nodes": nodes, "edges": edges, "derived_by_rule": rules}
