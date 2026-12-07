"""Graph schema (schema_version 1): labels, constraints and the vector index."""
from __future__ import annotations

SCHEMA_VERSION = 1
EMBED_DIM = 256

# Every label carries a string `id`; internal element ids are never used by this project.
LABELS = [
    "Meta", "File", "Symbol", "TestCase",
    "Run", "Agent", "Step", "TestRun", "TestFailure", "RootCause", "Invariant",
    "HistoricalIncident",
]

VECTOR_INDEXES = [
    # (name, label, property, filter property)
    ("incident_embedding", "HistoricalIncident", "embedding", "kind"),
]


def ensure_schema(conn) -> None:
    """Idempotently create the unique-id constraints (and later the vector indexes)."""
    for label in LABELS:
        conn.execute(
            f"CREATE CONSTRAINT {label.lower()}_id IF NOT EXISTS "
            f"FOR (n:{label}) REQUIRE n.id IS UNIQUE"
        )


def ensure_vector_indexes(conn) -> None:
    for name, label, prop, flt in VECTOR_INDEXES:
        conn.execute(
            f"CREATE VECTOR INDEX {name} IF NOT EXISTS FOR (n:{label}) ON (n.{prop}) WITH [n.{flt}] "
            f"OPTIONS {{indexConfig: {{`vector.dimensions`: {EMBED_DIM}, "
            f"`vector.similarity_function`: 'cosine'}}}}"
        )


SCHEMA_DOC = """\
Blackbox graph, schema_version 1. Every node has a string `id`; everything written during a run carries `seq`
(the global step counter). The world at time t is everything with seq <= t. Structure has seq 0.

Structure (seq 0): (:File)-[:CONTAINS]->(:Symbol {qname, kind, signature, file, line_start, line_end, body_hash});
  (:Symbol)-[:CALLS {count, resolution}]->(:Symbol); (:TestCase {nodeid, name})-[:COVERS]->(:Symbol) from real per-test coverage.
Execution: (:Agent)-[:EXECUTED {seq}]->(:Step {seq, ts, action, outcome, summary, detail, embedding})-[:IN_RUN]->(:Run).
  action: inspect | run_tests | hypothesize | lock_invariant | propose_edit.  outcome: ok | passed | failed | accepted | rejected | refused.
  (:Step)-[:INSPECTED]->(:Symbol); (:Step)-[:MODIFIED {before_hash, after_hash}]->(:Symbol) only for accepted edits;
  (:Step)-[:PROPOSED]->(:Symbol) for every proposed edit, accepted or rejected.
  (:Step)-[:RAN]->(:TestRun {passed, failed})-[:FAILED]->(:TestFailure {error_msg, stack, stack_embedding})-[:FAILURE_OF]->(:TestCase).
  (:Step)-[:HYPOTHESIZED]->(:RootCause {text, confidence})-[:EXPLAINS]->(:TestFailure).
  (:Step)-[:LOCKED]->(:Invariant {statement, test_nodeid, locked_by, active})-[:PROTECTS]->(:Symbol).
Guard: (:Step {outcome:'rejected'})-[:BLOCKED_BY {kind:'INVARIANT_BREACH', hops, failing_test, path}]->(:Invariant);
  (:Step)-[:CONFLICTS_WITH {kind:'STALE_BASE', base_seq, current_seq}]->(:Step).
Memory: (:HistoricalIncident {title, signature, fix_summary, embedding, synthetic:true}); (:TestFailure)-[:SIMILAR_TO {score}]->(:HistoricalIncident).
Vector index: incident_embedding on HistoricalIncident.embedding (256 dims, cosine; deterministic feature-hashing embedding).
"""