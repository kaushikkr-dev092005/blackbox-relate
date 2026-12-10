"""The canned questions behind the viewer's "Ask the graph" panel. One source of truth for the browser and the tests.

Every question is ONE read-only Cypher statement over the trace store. `scripts/export_viewer_data.py` writes this list to
`viewer/data/questions.json`; the viewer shows the exact text next to its result and runs it in Relate WASM. The Python tests
(`tests/trace/test_questions.py`) run the same text through the Python driver against the committed store and pin the
answers, so what the browser shows is what was verified.

Where a statement comes from an existing detector (stale reads, loops, hallucinations) it IS that detector's text, imported,
not a copy. Parameters: `$run` is the selected run; others are listed in each question's `params` with a default.
"""
from __future__ import annotations

from blackbox.trace import diff, hazards

# Last test run of the run, the writes it causally depends on, ranked by how much damage the graph already attributes to them.
FINAL_TEST = """
MATCH (fin:Event {run: $run, kind: 'test_run'}) WITH fin ORDER BY fin.seq DESC LIMIT 1"""
UPSTREAM_WRITES = """
MATCH p = SHORTEST 1 (fin)-[:DERIVED_FROM]->+(w:Event {kind: 'file_write'})
OPTIONAL MATCH (w)-[c:CLOBBERED]->(lost:Event)
WITH fin, w, length(p) AS hops, count(DISTINCT lost) AS clobbers
OPTIONAL MATCH (winner:Event)-[:CLOBBERED]->(w)
WITH fin, w, hops, clobbers, count(DISTINCT winner) AS was_clobbered
OPTIONAL MATCH (w)-[:WROTE]->(v:FileVersion)
RETURN w.seq AS seq, w.agent AS agent, v.path AS file, hops, clobbers, was_clobbered, fin.seq AS last_test_run
ORDER BY clobbers DESC, was_clobbered DESC, hops, seq"""

WHO_BROKE_THE_BUILD = FINAL_TEST + "\nWITH fin WHERE fin.status = 'fail'" + UPSTREAM_WRITES

BLAST_RADIUS = """
MATCH (t:Event {run: $run, seq: $seq})
MATCH p = SHORTEST 1 (t)<-[:DERIVED_FROM]-+(d:Event)
RETURN d.seq AS seq, d.kind AS kind, d.agent AS agent, d.name AS name, length(p) AS hops
ORDER BY seq"""

WHAT_THE_COMMIT_DEPENDS_ON = """
MATCH (c:Event {run: $run, kind: 'commit'}) WITH c ORDER BY c.seq DESC LIMIT 1
MATCH p = SHORTEST 1 (c)-[:DERIVED_FROM]->+(a:Event)
RETURN a.agent AS agent, count(*) AS ancestors, min(length(p)) AS nearest, max(length(p)) AS farthest
ORDER BY ancestors DESC"""

# Waste classes are written onto each event by `blackbox waste --materialise` (build_trace_store.py); this aggregates them.
WASTE = """
MATCH (e:Event {run: $run})
RETURN e.agent AS agent, e.waste AS class, count(*) AS events,
       sum(CASE WHEN e.kind = 'tool_call' THEN 1 ELSE 0 END) AS tool_calls,
       round(sum(coalesce(e.duration_ms, 0.0))) AS ms
ORDER BY agent, class"""

QUESTIONS = [
    {"id": "who-broke-build", "title": "Who broke the build?",
     "about": "Walks from the run's last test run back to the file writes it depends on, ranked by what the graph already "
              "records against each write: how many other writes it clobbered and whether it was itself clobbered. A heuristic over "
              "recorded evidence, not a verdict.",
     "cypher": WHO_BROKE_THE_BUILD, "params": {"run": "$run"}, "highlight": "seq"},
    {"id": "contributors", "title": "Which changes contributed to this run?",
     "about": "Upstream file writes connected to the final test run.",
     "cypher": FINAL_TEST + UPSTREAM_WRITES, "params": {"run": "$run"}, "highlight": "seq"},
    {"id": "blast-radius", "title": "What is the blast radius of event N?",
     "about": "Every event that depends, directly or through any chain, on event N. Reachability by shortest path.",
     "cypher": BLAST_RADIUS, "params": {"run": "$run", "seq": 57}, "highlight": "seq"},
    {"id": "stale-reads", "title": "Which reads were stale, and was anything lost?",
     "about": "An agent read a file version, another agent then replaced it, and the first agent later wrote the file from that old read. "
              "That is a fact about order. `effect` is the content check: `removed` or `partial` means the change did not survive in the "
              "bytes written; `preserved` means the write kept it. `end_state` says whether it is back at the end.",
     "cypher": hazards.STALE_READS.strip("\n"), "params": {"run": "$run"}, "highlight": "read_seq,overwritten_at,write_seq"},
    {"id": "clobbers", "title": "Which edit erased a colleague's change?",
     "about": "Supported losses only: an outdated read whose write removed (or partly removed) another agent's change. A stale read "
              "whose write kept the change is not listed. `affected` holds the lines concerned.",
     "cypher": hazards.CLOBBERS.strip("\n"), "params": {"run": "$run"}, "highlight": "write_seq,lost_event"},
    {"id": "assessments", "title": "Which edits could be assessed?",
     "about": "Every file write that replaced an earlier version, with its read freshness, effect and end state. `unassessable` "
              "means the evidence (the read, the declared base, or a snapshot) was missing or the text was ambiguous; it is not the same as clean.",
     "cypher": hazards.ASSESSMENTS.strip("\n"), "params": {"run": "$run"}, "highlight": "write_seq"},
    {"id": "waste", "title": "How much work was wasted?",
     "about": "Events by agent and class: contributing (upstream of the final outcome), no_op, reverted, unused. Classes come from "
              "`blackbox waste`; tokens and cost are not recorded (the agents are scripted).",
     "cypher": WASTE, "params": {"run": "$run"}, "highlight": None},
    {"id": "loops", "title": "Which agent is stuck in a loop?",
     "about": "The same agent making the same failing call and getting the same failing result at least `$min` times.",
     "cypher": hazards.LOOPS.strip("\n"), "params": {"run": "$run", "min": 3}, "highlight": "seqs"},
    {"id": "hallucinated-api", "title": "Which API did an agent invent?",
     "about": "A name the runtime reported missing, and the first write that introduced a call to it.",
     "cypher": hazards.HALLUCINATIONS.strip("\n"), "params": {"run": "$run"}, "highlight": "introduced_at"},
    {"id": "commit-depends-on", "title": "What does the final commit depend on?",
     "about": "The ancestor cone of the last commit, counted per agent.",
     "cypher": WHAT_THE_COMMIT_DEPENDS_ON, "params": {"run": "$run"}, "highlight": None},
]


# Cones of one event (the Cone tab). The descendants statement is the blast-radius question.
CONES = {
    "ancestors": """
MATCH (t:Event {run: $run, seq: $seq})
MATCH p = SHORTEST 1 (t)-[:DERIVED_FROM]->+(a:Event)
RETURN a.seq AS seq, a.kind AS kind, a.agent AS agent, a.name AS name, length(p) AS hops
ORDER BY seq""",
    "descendants": BLAST_RADIUS,
}

# The Diff tab: the statements of blackbox/trace/diff.py, imported, not copied.
DIFFS = {"align": diff.ALIGN, "added": diff.ADDED, "same_count": diff.SAME_COUNT, "test_flips": diff.TEST_FLIPS}

# The recorded run that a fork or replay was derived from (up its FORKED_FROM lineage).
BASE_RUN = """
MATCH (r:Run {id: $run})-[:FORKED_FROM*1..3]->(p:Run {kind: 'recorded'})
RETURN p.id AS base"""


def by_id(qid: str) -> dict:
    return next(q for q in QUESTIONS if q["id"] == qid)


def bind(question: dict, run: str, **override) -> dict:
    """Concrete parameter values for a question."""
    out = {}
    for k, v in question["params"].items():
        out[k] = run if v == "$run" else override.get(k, v)
    return out
