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
