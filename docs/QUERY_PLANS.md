# Query plans

`EXPLAIN` output from Relate 1.5.0 on `demo-flight.rl`, produced by `python scripts/capture_plans.py`. Operators are the engine's own; estimated rows are the planner's guesses (`defaulted` means no statistics, not a measurement).

## Q1: Blast radius

Symbols within 3 call hops of a symbol (either direction), with the tests that cover them and the active invariants protecting them.

```cypher
MATCH p = (s:Symbol {id: $id})-[:CALLS]-{0,3}(n:Symbol)
WITH n, min(length(p)) AS hops
OPTIONAL MATCH (t:TestCase)-[:COVERS]->(n)
OPTIONAL MATCH (i:Invariant {active: true})-[:PROTECTS]->(n)
RETURN n.id AS symbol, hops, collect(DISTINCT t.nodeid) AS tests, collect(DISTINCT i.id) AS invariants
ORDER BY hops, symbol
```

```text
EagerAggregation  [4 item(s), keys: symbol, hops, aggregation, ordered]
  Optional(Expand)  [(n)<-[:PROTECTS]-(i:Invariant), optional, strategy: Walker]
    Optional(Expand)  [(n)<-[:COVERS]-(t:TestCase), optional, strategy: Walker]
      EagerAggregation  [2 item(s), keys: n, aggregation]
        NodeIndexSeek  [RANGE INDEX s:Symbol(id) WHERE id = $id, p = (s:Symbol)-[:CALLS*0..3]-(n:Symbol), strategy: FrontierNfa]  (est. rows 1)
          NodeIndexSeek  [RANGE INDEX s:Symbol(id) WHERE id = $id]  (est. rows 1)
          Expand  [(s:Symbol)-[:CALLS*0..3]-(n:Symbol)]  (est. rows 1)
```

## Q2: Cross-agent: modified near a failing test, inside another agent's invariant

Symbols modified by agent A in the last N seqs that sit within 3 call hops of a failing test and inside an invariant locked by agent B. Traversal and agent provenance in one statement; vector search cannot express it.

```cypher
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
ORDER BY edit_seq, failing_test, invariant
```

```text
ProduceResults  [10 item(s), ordered]
  EagerAggregation  [10 item(s), keys: a, ed, s, t, test_hops, b, lk, i, p, aggregation]
    Expand  [pi = (s)-[:CALLS*0..3]-(p), strategy: FrontierNfa]
      NodeIndexSeek  [RANGE INDEX b:Agent(id) WHERE id = $agent_b, (b:Agent)-[:EXECUTED]->(lk:Step)-[:LOCKED]->(i:Invariant)-[:PROTECTS]->(p:Symbol), strategy: MorselPipeline]  (est. rows 1)
        EagerAggregation  [5 item(s), keys: a, ed, s, t, aggregation]
          Expand  [pt = (c)-[:CALLS*0..3]-(s), strategy: FrontierNfa]
            Expand  [(c:Symbol)<-[:COVERS]-(t:TestCase)<-[:FAILURE_OF]-(tf:TestFailure), strategy: MorselPipeline]  (est. rows 48)
              NodeIndexSeek  [RANGE INDEX a:Agent(id) WHERE id = $agent_a, (a:Agent)-[:EXECUTED]->(ed:Step)-[m:MODIFIED]->(s:Symbol), WHERE filter, strategy: MorselPipeline]  (est. rows 1)
                NodeIndexSeek  [RANGE INDEX a:Agent(id) WHERE id = $agent_a]  (est. rows 1)
                Expand  [(a:Agent)-[:EXECUTED]->(ed:Step)]  (est. rows 4)
                Expand  [(ed:Step)-[m:MODIFIED]->(s:Symbol)]  (est. rows 1)
        NodeIndexSeek  [RANGE INDEX b:Agent(id) WHERE id = $agent_b]  (est. rows 1)
        Expand  [(b:Agent)-[:EXECUTED]->(lk:Step)]  (est. rows 4)
        Expand  [(lk:Step)-[:LOCKED]->(i:Invariant)]  (est. rows 2)
        Expand  [(i:Invariant)-[:PROTECTS]->(p:Symbol)]  (est. rows 2)
```

## Q3: Root-cause chain

From a failure: the root cause that explains it, the test, the symbol, the accepted edit that touched it, the rejection that preceded the edit, and the final green run. path_nodes is the path to highlight.

```cypher
MATCH p = (ed:Step)-[:MODIFIED]->(s:Symbol)<-[:COVERS]-(t:TestCase)<-[:FAILURE_OF]-(tf:TestFailure {id: $failure})<-[:EXPLAINS]-(rc:RootCause)
WITH p, ed, rc ORDER BY rc.confidence DESC, ed.seq LIMIT 1
MATCH (v:Step)-[:RAN]->(tr:TestRun) WHERE tr.failed = 0 AND tr.seq > ed.seq
WITH p, ed, v, tr ORDER BY tr.seq DESC LIMIT 1
OPTIONAL MATCH (rj:Step {action: 'propose_edit', outcome: 'rejected'})-[:BLOCKED_BY]->(i:Invariant) WHERE rj.seq < ed.seq
RETURN [x IN nodes(p) | x.id] AS path_nodes, [r IN relationships(p) | type(r)] AS path_rels, length(p) AS path_length,
       v.id AS green_step, tr.id AS green_run, collect(DISTINCT rj.id) AS rejected_steps,
       collect(DISTINCT i.id) AS blocking_invariants
```

```text
EagerAggregation  [7 item(s), keys: path_nodes, path_rels, path_length, green_step, green_run, aggregation]
  Optional(Expand)  [(i:Invariant)<-[:BLOCKED_BY]-(rj:Step), optional, WHERE filter, strategy: Walker]  (est. rows 2)
    Projection  [4 item(s), ordered, limit]
      Expand  [(tr:TestRun)<-[:RAN]-(v:Step), WHERE filter, strategy: MorselPipeline]  (est. rows 1)
        Projection  [3 item(s), ordered, limit]
          Expand  [p = (ed:Step)-[:MODIFIED]->(s:Symbol)<-[:COVERS]-(t:TestCase)<-[:FAILURE_OF]-(tf:TestFailure)<-[:EXPLAINS]-(rc:RootCause), strategy: MorselPipeline]  (est. rows 10)
```

## Q4: Hybrid recall for a failure

Top-k historical incidents (SYNTHETIC seed data) nearest to a failure's stack embedding by index-backed SEARCH, then a traversal from the failure to the symbols its test covers that have the same kind as the incident's fix target.

```cypher
MATCH (tf:TestFailure {id: $failure})
MATCH (h:HistoricalIncident)
SEARCH h IN (VECTOR INDEX incident_embedding FOR tf.stack_embedding LIMIT $k) SCORE AS score
OPTIONAL MATCH (tf)-[:FAILURE_OF]->(:TestCase)-[:COVERS]->(s:Symbol) WHERE s.kind = h.symbol_kind
RETURN h.id AS incident, h.title AS title, round(score, 3) AS score, h.fix_summary AS fix,
       h.synthetic AS synthetic, count(DISTINCT s) AS same_kind_symbols
ORDER BY score DESC
```

```text
EagerAggregation  [6 item(s), keys: incident, title, score, fix, synthetic, aggregation, ordered]
  Optional(Expand)  [(tf)-[:FAILURE_OF]->(:TestCase)-[:COVERS]->(s:Symbol), optional, WHERE filter, strategy: Walker]
    NodeByLabelScan  [(h:HistoricalIncident), SEARCH, strategy: Walker]  (est. rows 12)
      NodeIndexSeek  [RANGE INDEX tf:TestFailure(id) WHERE id = $failure, strategy: MorselPipeline]  (est. rows 1)
```

## Q5: Conflict audit

Pairs of steps by different agents where a later edit proposal lands within 3 call hops of a symbol another agent earlier modified, proposed or locked, inside a seq window.

```cypher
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
ORDER BY later_seq, earlier_seq
```

```text
ProduceResults  [9 item(s), ordered]
  EagerAggregation  [7 item(s), keys: a1, s1, x, a2, s2, y, aggregation]
    Expand  [p = (x)-[:CALLS*0..3]-(y), strategy: FrontierNfa]
      Projection  [6 item(s), WHERE filter]
        Optional(Expand)  [(z:Invariant)-[:PROTECTS]->(y0:Symbol), optional, strategy: Walker]  (est. rows 2)
          Expand  [(a2:Agent)-[:EXECUTED]->(s2:Step)-[:LOCKED|:MODIFIED|:PROPOSED]->(z), WHERE filter, strategy: MorselPipeline]  (est. rows 3)
            Expand  [(a1:Agent)-[:EXECUTED]->(s1:Step)-[:PROPOSED]->(x:Symbol), strategy: MorselPipeline]  (est. rows 3)
```
