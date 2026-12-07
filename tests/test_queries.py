"""Each preset Q1-Q5 against the committed recording (stores/demo-flight.rl), with exact expectations."""
from pathlib import Path

import pytest

from blackbox import queries
from blackbox.store import open_store

FLIGHT = Path(__file__).resolve().parents[1] / "stores" / "demo-flight.rl"
pytestmark = pytest.mark.skipif(not FLIGHT.exists(), reason="run `python -m blackbox demo` first")


@pytest.fixture(scope="module")
def conn():
    c = open_store(FLIGHT, read_only=True)
    yield c
    c.close()


def test_q1_blast_radius_of_the_shared_helper_finds_the_invariants(conn):
    rows = queries.run_preset(conn, "Q1", {"id": "ledger.money.round_money"})
    by = {r["symbol"]: r for r in rows}
    assert by["ledger.money.round_money"]["hops"] == 0
    assert by["ledger.tax.tax_amount"]["hops"] == 1 and by["ledger.tax.tax_amount"]["invariants"]
    assert by["ledger.currency.convert"]["invariants"]
    assert "tests/test_tax.py::test_tax_rounds_half_even_on_exact_half_cent" in by["ledger.tax.tax_amount"]["tests"]
    assert all(r["hops"] <= 3 for r in rows)


def test_q2_flagship_cross_agent_query(conn):
    rows = queries.run_preset(conn, "Q2")
    assert rows and {r["modified_by"] for r in rows} == {"patcher"} and {r["locked_by"] for r in rows} == {"investigator"}
    assert {r["symbol"] for r in rows} == {"ledger.lineitem.line_total"}
    assert {r["protected"] for r in rows} == {"ledger.tax.tax_amount", "ledger.currency.convert"}
    assert all(r["inv_hops"] <= 3 and r["test_hops"] <= 3 for r in rows)
    # agents are part of the question: asking for a different locker gives nothing
    assert queries.run_preset(conn, "Q2", {"agent_b": "verifier"}) == []
    # a window that excludes the edit (head - n >= edit seq) gives nothing
    assert queries.run_preset(conn, "Q2", {"n": 1, "head": 99}) == []


def test_q3_root_cause_chain(conn):
    (row,) = queries.run_preset(conn, "Q3")
    assert row["path_rels"] == ["MODIFIED", "COVERS", "FAILURE_OF", "EXPLAINS"] and row["path_length"] == 4
    assert row["path_nodes"][1] == "ledger.lineitem.line_total" and row["path_nodes"][-1].startswith("rootcause-")
    assert row["rejected_steps"] and row["blocking_invariants"] and row["green_run"].startswith("testrun-")


def test_q4_hybrid_recall_returns_synthetic_incidents_with_a_graph_traversal(conn):
    rows = queries.run_preset(conn, "Q4", {"k": 4})
    assert len(rows) == 4 and all(r["synthetic"] is True for r in rows)
    assert [r["score"] for r in rows] == sorted((r["score"] for r in rows), reverse=True)
    assert all(r["same_kind_symbols"] >= 1 for r in rows)  # the traversal half of the statement
    kinds = {r["id"]: r["kind"] for r in (x.data() for x in conn.execute(
        "MATCH (h:HistoricalIncident) RETURN h.id AS id, h.kind AS kind").fetchall())}
    assert {kinds[r["incident"]] for r in rows[:3]} == {"rounding"}  # the nearest hits are rounding incidents


def test_q4_finds_the_incident_that_shares_no_identifiers_with_the_demo_but_only_modestly(conn):
    """INC-001 is the same failure pattern in another module (shipping fees) with different identifiers.

    What this proves, honestly: the lexical hashing embedding places it above clearly unrelated incidents on average,
    but below incidents that repeat the demo's own identifiers. It is not evidence of semantic understanding."""
    failures = [r["id"] for r in (x.data() for x in conn.execute("MATCH (tf:TestFailure) RETURN tf.id AS id").fetchall())]
    ranks, mine, others = [], [], []
    for f in failures:
        rows = queries.run_preset(conn, "Q4", {"failure": f, "k": 12})
        order = [r["incident"] for r in rows]
        ranks.append(order.index("INC-001") + 1)
        mine.append(next(r["score"] for r in rows if r["incident"] == "INC-001"))
        others += [r["score"] for r in rows if r["incident"] in {"INC-005", "INC-006", "INC-007", "INC-008", "INC-009", "INC-010", "INC-011", "INC-012"}]
    assert max(ranks) <= 5, ranks
    assert sum(mine) / len(mine) > sum(others) / len(others)


def test_q4_typed_text_uses_the_same_index(conn):
    rows = queries.run_preset(conn, "Q4t", {"q": __import__("blackbox.embedding", fromlist=["embed"]).embed(
        "FileNotFoundError No such file or directory write_report"), "k": 1})
    assert rows[0]["incident"] == "INC-005"


def test_q5_conflict_audit_pairs_the_rejected_proposal_with_the_locks(conn):
    rows = queries.run_preset(conn, "Q5")
    rejected = [r for r in rows if r["later_outcome"] == "rejected"]
    assert {r["conflicting_symbol"] for r in rejected} == {"ledger.tax.tax_amount", "ledger.currency.convert"}
    assert all(r["later_agent"] == "patcher" and r["earlier_agent"] == "investigator" for r in rows)
    assert all(r["earlier_seq"] < r["later_seq"] and r["hops"] <= 3 for r in rows)


def test_failures_are_linked_to_similar_synthetic_incidents(conn):
    rows = [r.data() for r in conn.execute(
        "MATCH (tf:TestFailure)-[s:SIMILAR_TO]->(h:HistoricalIncident) RETURN tf.id AS tf, h.id AS h, s.score AS score, "
        "h.synthetic AS syn").fetchall()]
    assert rows and all(r["syn"] and r["score"] >= queries.MIN_SIMILARITY for r in rows)