# Query cookbook

The Cypher behind each feature, copied from the code that runs it (`blackbox/trace/*.py`). Every statement here ran against Relate 1.5.0 on `stores/trace.rl`; parameters are `$name`. Terminology follows [SCHEMA.md](SCHEMA.md). For the guard recording's Q1 to Q5 see the README.

## Acceptance counts (`python -m blackbox counts RUN`)

```cypher
MATCH (a:Event {run: $run})-[d:DERIVED_FROM]->(:Event) RETURN d.rule AS rule, count(d) AS n ORDER BY rule
```

## Cones: ancestors and blast radius (`blame`)

Reachability by shortest path. An unbounded `*` enumerates paths and does not finish on this graph ([RELATE_NOTES.md](RELATE_NOTES.md) 1a).

```cypher
MATCH p = SHORTEST 1 (t:Event {id: $id})-[:DERIVED_FROM]->+(a:Event)      // what influenced t
RETURN a.seq AS seq, a.kind AS kind, a.agent AS agent, length(p) AS hops ORDER BY seq

MATCH p = SHORTEST 1 (t:Event {id: $id})<-[:DERIVED_FROM]-+(d:Event)      // what t influenced
RETURN d.seq AS seq, d.kind AS kind, d.agent AS agent, length(p) AS hops ORDER BY seq
```

The causal path from a target to a candidate, with the rule on each edge:

```cypher
MATCH (t:Event {id: $id}), (c:Event {id: $cand})
MATCH p = SHORTEST 1 (t)-[:DERIVED_FROM]->+(c)
RETURN length(p) AS hops, [x IN nodes(p) | toString(x.seq) + ' ' + x.agent + ' ' + x.kind + ' ' + x.name] AS labels,
       [r IN relationships(p) | r.rule] AS rules
```

## Stale read and clobber (`hazards`)

Agent A read version `old` of file F; a different agent superseded it with `lost`; A later wrote F from a result that depends on that read. The write must be to the **same file**: an earlier, looser version of this query (any write downstream of the read) flagged a false positive on the clean control run, because an agent's plan consumes all of its reads.

```cypher
MATCH (r:Event {run: $run, kind: 'file_read'})-[:READ]->(old:FileVersion)<-[:SUPERSEDES]-(lost:FileVersion)<-[:WROTE]-(w:Event)
MATCH (ed:Event {run: $run, kind: 'file_write'})-[:WROTE]->(out:FileVersion)
WHERE ed.agent = r.agent AND w.agent <> r.agent AND old.path = out.path
  AND r.seq < w.seq AND w.seq < ed.seq
  AND EXISTS { (ed)-[:DERIVED_FROM*1..8]->(r) }
OPTIONAL MATCH (out)-[:SUPERSEDES]->(replaced:FileVersion)
RETURN DISTINCT r.seq AS read_seq, r.agent AS reader, old.id AS stale_version, w.seq AS overwritten_at, w.agent AS other_agent,
       lost.id AS lost_version, ed.seq AS write_seq, out.id AS clobbering_version, (replaced.id = lost.id) AS overwrote_it
```

The bounded `*1..8` is safe here because it is inside an `EXISTS` and only tests that one path exists.

## Doom loop

```cypher
MATCH (e:Event {run: $run, kind: 'error'})
WITH e.agent AS agent, e.call_hash AS call, e.payload_hash AS error, collect(e.seq) AS seqs, count(*) AS n
WHERE n >= $min
RETURN agent, call, error, n, seqs ORDER BY seqs[0]
```

## Hallucinated API

A name the runtime reported missing, and the writes whose content calls it.

```cypher
MATCH (err:Event {run: $run, kind: 'error'}) WHERE err.payload CONTAINS 'has no attribute'
WITH min(err.seq) AS first_error, count(*) AS errors, split(split(err.payload, 'has no attribute \'')[1], '\'')[0] AS missing
MATCH (w:Event {run: $run, kind: 'file_write'})-[:WROTE]->(v:FileVersion) WHERE v.content CONTAINS (missing + '(')
RETURN missing, first_error, errors, collect(DISTINCT w.agent) AS agents, collect(DISTINCT v.id) AS versions, min(w.seq) AS introduced_at
```

## Materialised findings

`blackbox hazards RUN` writes `(:Event)-[:STALE_READ {severity, ...}]->(:Event)`, `(:Event)-[:CLOBBERED {...}]->(:Event)` and `(:Loop)-[:REPEATS]->(:Event)`; running it twice leaves one of each.

```cypher
MATCH (reader:Event)-[s:STALE_READ]->(overwriter:Event) RETURN reader.seq, overwriter.seq, s.severity, s.lost_version
```
