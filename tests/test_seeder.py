from pathlib import Path

import pytest

from blackbox.astgraph import build_code_graph
from blackbox.store import StoreLocked, open_store, rows

REPO = Path(__file__).resolve().parents[1]
INVARIANT_TEST = "tests/test_tax.py::test_tax_rounds_half_even_on_exact_half_cent"


def test_ast_graph_resolves_known_calls():
    g = build_code_graph(REPO / "demo-target")
    assert ("ledger.tax.tax_amount", "ledger.money.round_money") in g.calls
    assert ("ledger.lineitem.line_total", "ledger.money.round_money") in g.calls
    assert g.calls[("ledger.invoice.Invoice.subtotal", "ledger.lineitem.LineItem.amount")]["resolution"] == "unique-method"
    # unresolved and external calls are counted, never dropped silently
    assert g.unresolved_calls > 0 and g.external_calls > 0


def test_ast_graph_hops_match_demo_story():
    g = build_code_graph(REPO / "demo-target")
    assert g.hops("ledger.money.round_money", "ledger.tax.tax_amount") == 1
    assert g.hops("ledger.lineitem.line_total", "ledger.tax.tax_amount") == 2


def test_seeded_store_counts(seeded):
    store, summary = seeded
    conn = open_store(store, read_only=True)
    counts = {r["l"]: r["c"] for r in rows(conn.execute("MATCH (n) RETURN labels(n)[0] AS l, count(n) AS c"))}
    assert counts == {"File": 14, "Symbol": summary["symbols"], "TestCase": 40, "Meta": 1, "HistoricalIncident": 12}
    n_calls = rows(conn.execute("MATCH ()-[r:CALLS]->() RETURN count(r) AS c"))[0]["c"]
    assert n_calls == summary["calls"] > 40
    assert rows(conn.execute("MATCH (t:TestCase {outcome_at_seed:'failed'}) RETURN count(t) AS c"))[0]["c"] == 4
    meta = rows(conn.execute("MATCH (m:Meta {id:'seed'}) RETURN m.unresolved_calls AS u, m.coverage_method AS cm"))[0]
    assert meta["u"] == summary["unresolved_calls"] and "coverage.py" in meta["cm"]
    conn.close()


def test_every_node_has_id_and_seq_zero(seeded):
    conn = open_store(seeded[0], read_only=True)
    assert rows(conn.execute("MATCH (n) WHERE n.id IS NULL OR n.seq <> 0 RETURN count(n) AS c"))[0]["c"] == 0
    assert rows(conn.execute("MATCH ()-[r]->() WHERE r.seq <> 0 RETURN count(r) AS c"))[0]["c"] == 0
    conn.close()


def test_coverage_links_tests_to_the_symbols_they_execute(seeded):
    conn = open_store(seeded[0], read_only=True)
    cov = {r["s"] for r in rows(conn.execute(
        "MATCH (:TestCase {id: $t})-[:COVERS]->(s:Symbol) RETURN s.id AS s", {"t": INVARIANT_TEST}))}
    assert {"ledger.tax.tax_amount", "ledger.money.round_money", "ledger.money.to_decimal"} <= cov
    assert "ledger.lineitem.line_total" not in cov
    conn.close()


def test_blast_radius_from_helper_reaches_invariant_test(seeded):
    """Q1 prototype: symbols within 3 CALLS hops of the helper, and the tests covering them."""
    conn = open_store(seeded[0], read_only=True)
    found = rows(conn.execute(
        "MATCH (s:Symbol {id: $id})-[:CALLS]-{1,3}(n:Symbol) "
        "MATCH (t:TestCase)-[:COVERS]->(n) WHERE t.id = $t RETURN DISTINCT n.id AS n",
        {"id": "ledger.money.round_money", "t": INVARIANT_TEST}))
    assert "ledger.tax.tax_amount" in {r["n"] for r in found}
    conn.close()


def test_second_writer_gets_clear_single_writer_message(tmp_path):
    path = tmp_path / "x.rl"
    first = open_store(path)
    with pytest.raises(StoreLocked) as err:
        open_store(path)
    assert "one writer process" in str(err.value)
    first.close()