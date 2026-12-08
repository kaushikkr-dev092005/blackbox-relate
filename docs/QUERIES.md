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
  AND (NOT EXISTS { (:Run {id: $run, scenario: 'blackbox-edits/1'}) } OR
       (EXISTS { (ed)-[:READ]->(old) } AND EXISTS { (ed)-[:DERIVED_FROM {rule: 'dataflow'}]->(r) }))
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

## Waste (`waste`)

Classes by Cypher; the classification is computed by `blackbox waste` and written onto each event (`e.waste`) by `scripts/build_trace_store.py`, so the browser's heatmap is a plain aggregation. **Contributing** is the data-flow ancestor cone (`consumes`, `call`, `result`, `dataflow`, `version`; not `workspace` or `supersedes`, or almost everything would be upstream of the final commit) of the final commit and of the writers of each file's final version:

```cypher
MATCH (v:FileVersion {run: $run}) WHERE v.version_no > 0 AND NOT EXISTS { MATCH (n:FileVersion)-[:SUPERSEDES]->(v) }
MATCH (w:Event)-[:WROTE]->(v) RETURN DISTINCT w.seq AS seq
```

```cypher
MATCH (root:Event {run: $run}) WHERE root.seq IN $roots
MATCH p = SHORTEST 1 (root)((x)-[d:DERIVED_FROM]->(y) WHERE d.rule IN ['consumes', 'call', 'result', 'dataflow', 'version']){0,80}(a:Event)
RETURN DISTINCT a.seq AS seq
```

**No-op** work: a write whose content equals the version it replaced, and test runs that re-test an identical tree. The rule for tests is **the same agent, the same workspace tree, at least three times in total, not necessarily consecutive**: the first run of the group is the real one, the rest are redundant. A single confirmation re-run before a commit (two runs) is not waste, and the clean control run has one.

```cypher
MATCH (w:Event {run: $run, kind: 'file_write'})-[:WROTE]->(v:FileVersion)-[:SUPERSEDES]->(o:FileVersion)
WHERE v.content_hash = o.content_hash RETURN DISTINCT w.step AS step
```

```cypher
MATCH (e:Event {run: $run, kind: 'test_run'})
WITH e.agent AS agent, e.workspace AS tree, e
WITH agent, tree, collect(e) AS runs WHERE size(runs) >= $min
UNWIND runs[1..] AS r
RETURN DISTINCT r.step AS step
```

**Reverted**: a write clobbered by another agent from a stale read (the same definition of "lost" as the hazards):

```cypher
MATCH (:Event {run: $run})-[c:CLOBBERED]->(lostw:Event)
RETURN DISTINCT lostw.step AS step
```

## Fork and taint (`fork`, `taint`, `replay`)

The descendant cone of an intervened step, by Cypher; `replay` re-executes only these steps and reuses the recorded rest:

```cypher
MATCH (s:Event {run: $run, step: $step})
MATCH p = SHORTEST 1 (s)<-[:DERIVED_FROM]-+(d:Event)
RETURN DISTINCT d.step AS step
```

## Diff (`diff`)

Two runs align on `ekey`, a key that is stable across a fork and its replay; the payload hash then says same or changed:

```cypher
MATCH (a:Event {run: $a})
OPTIONAL MATCH (b:Event {run: $b, ekey: a.ekey})
WITH a, b WHERE b IS NULL OR a.payload_hash <> b.payload_hash
RETURN a.ekey AS ekey, a.seq AS a_seq, b.seq AS b_seq, a.kind AS kind, a.agent AS agent,
       CASE WHEN b IS NULL THEN 'removed' ELSE 'changed' END AS change, a.status AS a_status, b.status AS b_status
ORDER BY coalesce(b.seq, a.seq)
```

```cypher
MATCH (b:Event {run: $b})
WHERE NOT EXISTS { MATCH (a:Event {run: $a, ekey: b.ekey}) }
RETURN b.ekey AS ekey, b.seq AS b_seq, b.kind AS kind, b.agent AS agent, b.status AS b_status ORDER BY b_seq
```

```cypher
MATCH (ea:Event {run: $a, kind: 'test_run'}) WITH max(ea.seq) AS sa
MATCH (eb:Event {run: $b, kind: 'test_run'}) WITH sa, max(eb.seq) AS sb
MATCH (:Event {run: $a, seq: sa})-[ta:TRIGGERED]->(xa:Test)
MATCH (:Event {run: $b, seq: sb})-[tb:TRIGGERED]->(xb:Test {run: $b, nodeid: xa.nodeid})
WHERE ta.result <> tb.result
RETURN xa.nodeid AS test, ta.result AS before, tb.result AS after ORDER BY test
```

## Ask the graph (the viewer)

The eight canned questions of the trace viewer are in [`blackbox/trace/questions.py`](../blackbox/trace/questions.py), shipped to the browser as `viewer/data/questions.json`, and pinned by `tests/trace/test_questions.py`. For example, **who broke the build?** (the writes behind the last test run, ranked by what the graph already records against them):

```cypher
MATCH (fin:Event {run: $run, kind: 'test_run'}) WITH fin ORDER BY fin.seq DESC LIMIT 1
WITH fin WHERE fin.status = 'fail'
MATCH p = SHORTEST 1 (fin)-[:DERIVED_FROM]->+(w:Event {kind: 'file_write'})
OPTIONAL MATCH (w)-[c:CLOBBERED]->(lost:Event)
WITH fin, w, length(p) AS hops, count(DISTINCT lost) AS clobbers
OPTIONAL MATCH (winner:Event)-[:CLOBBERED]->(w)
WITH fin, w, hops, clobbers, count(DISTINCT winner) AS was_clobbered
OPTIONAL MATCH (w)-[:WROTE]->(v:FileVersion)
RETURN w.seq AS seq, w.agent AS agent, v.path AS file, hops, clobbers, was_clobbered, fin.seq AS last_test_run
ORDER BY clobbers DESC, was_clobbered DESC, hops, seq
```

Lesson from writing it: in Cypher, a chain of `WITH ... collect(...)` stages silently returns **no rows** if an early stage matches nothing, so "how much was wasted" is a single aggregation over a stored class, not a chain of set differences.
