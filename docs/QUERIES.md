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

## Lost updates (`hazards`): three conclusions, not one

An older rule called a write `CLOBBERED` whenever it cited a read that another agent's write had since replaced. That is a fact about **order**. A write built on an old read can keep the other agent's change, and the old rule reported it as lost. `blackbox hazards` now answers three questions separately (the decision is `blackbox/trace/effects.py`, because it compares file *content*, which Cypher cannot diff):

1. **Read freshness**: `current`, `outdated`, or `insufficient` evidence. Needs the observed read, the write's declared base and the head just before the write.
2. **Effect at the write**: `preserved`, `removed`, `partial` or `indeterminate`. Each hunk the intervening version changed is checked against the resulting bytes. Repeated text, whitespace-only changes and missing snapshots abstain. Removal is a content fact; intent is not inferred.
3. **State at the end**: `preserved`, `still missing`, `restored`, `partially restored` or `unknown`. A loss that a later edit restores stays visible.

Only an `outdated` read with a `removed` or `partial` effect is `CLOBBERED`. The facts the decision needs, as Cypher:

```cypher
MATCH (v:FileVersion {run: $run})
OPTIONAL MATCH (w:Event)-[:WROTE]->(v)
RETURN v.id AS id, v.path AS path, v.version_no AS no, v.content AS content, w.seq AS writer_seq, w.agent AS writer
ORDER BY path, no
```

```cypher
MATCH (ed:Event {run: $run, kind: 'file_write'})-[:WROTE]->(out:FileVersion)
OPTIONAL MATCH (ed)-[:READ]->(base:FileVersion)
RETURN ed.seq AS seq, ed.agent AS agent, out.path AS path, out.version_no AS out_no, base.version_no AS base_no
ORDER BY seq
```

The read a write was built on is its **declared input**: a `file_read` it is `DERIVED_FROM` by a `dataflow` edge, directly (imported traces) or through the read's `tool_result` (scripted runs). A git parent or a timestamp is never used.

```cypher
MATCH (ed:Event {run: $run, kind: 'file_write'})-[:WROTE]->(out:FileVersion)
MATCH (ed)-[:DERIVED_FROM {rule: 'dataflow'}]->(x:Event)
OPTIONAL MATCH (x)-[:DERIVED_FROM {rule: 'result'}]->(fr:Event {kind: 'file_read'})
WITH ed, out, CASE WHEN x.kind = 'file_read' THEN x ELSE fr END AS r
WHERE r IS NOT NULL AND r.agent = ed.agent AND r.seq < ed.seq
MATCH (r)-[:READ]->(obs:FileVersion {path: out.path})
RETURN ed.seq AS write_seq, r.seq AS read_seq, obs.version_no AS observed_no
ORDER BY write_seq, read_seq
```

The result is materialised so the browser (which cannot run Python) can ask the same questions. Outdated reads, with what the content check concluded:

```cypher
MATCH (r:Event {run: $run, kind: 'file_read'})-[s:STALE_READ]->(w:Event {run: $run})
MATCH (ed:Event {run: $run, kind: 'file_write', agent: r.agent})-[:ASSESSED]->(a:Assessment {freshness: 'outdated', read_seq: r.seq})
WHERE a.write_seq = ed.seq AND s.write_seq = ed.seq
RETURN r.seq AS read_seq, r.agent AS reader, s.stale_version AS stale_version, w.seq AS overwritten_at, w.agent AS other_agent,
       s.lost_version AS lost_version, ed.seq AS write_seq, s.effect AS effect, s.end_state AS end_state, s.severity AS severity
ORDER BY read_seq, overwritten_at
```

Supported losses only:

```cypher
MATCH (ed:Event {run: $run})-[c:CLOBBERED]->(w:Event {run: $run})
RETURN ed.seq AS write_seq, ed.agent AS writer, w.seq AS lost_event, w.agent AS other_agent, c.effect AS effect, c.end_state AS end_state,
       c.severity AS severity, c.lost_version AS lost_version, c.clobbering_version AS clobbering_version, c.affected AS affected
ORDER BY write_seq, lost_event
```

What was assessed and why a write could not be (`unassessable` is not the same as clean):

```cypher
MATCH (ed:Event {run: $run})-[:ASSESSED]->(a:Assessment)
RETURN ed.seq AS write_seq, ed.agent AS writer, a.path AS path, a.freshness AS freshness, a.effect AS effect, a.end_state AS end_state,
       a.verdict AS verdict, a.reasons AS reasons
ORDER BY write_seq
```

Stores recorded before `assess/2` hold `CLOBBERED` edges from the old rule and have no `Assessment` nodes (`Run.assessment_algo` is unset). The viewer says so; `python scripts/migrate_derived.py` rebuilds only derived data and re-verifies every pinned hash.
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

`blackbox hazards RUN` writes `(:Event)-[:ASSESSED]->(:Assessment)`, `(:Event)-[:STALE_READ {effect, end_state, severity, ...}]->(:Event)`, `(:Event)-[:CLOBBERED {effect, end_state, affected, ...}]->(:Event)` and `(:Loop)-[:REPEATS]->(:Event)`; running it twice leaves one of each. Only derived data is replaced; events, versions and the hash chain are untouched.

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
