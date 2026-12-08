import threading

import pytest

from blackbox.gateway import ToolError
from tests.conftest import TAX_TEST, swap

HELPER = "ledger.money.round_money"
CALL_SITE = "ledger.lineitem.line_total"
TAX = "ledger.tax.tax_amount"


def locked(gw):
    return gw.lock_invariant("investigator", TAX, "tax rounds half-even", TAX_TEST)


def test_invariant_breach_rejects_helper_edit_and_records_the_path(gw):
    inv = locked(gw)
    assert inv["locked"]
    before = (gw.tree / "ledger/money.py").read_text()
    r = gw.propose_edit("patcher", HELPER, swap(gw, HELPER, "ROUND_HALF_EVEN", "ROUND_HALF_UP"), "obvious", gw.seq)
    assert not r["accepted"] and r["kind"] == "INVARIANT_BREACH"
    assert r["blocked_by"][0]["hops"] == 1 and r["blocked_by"][0]["path"] == [HELPER, TAX]
    assert "locked by investigator" in r["message"] and TAX_TEST in r["message"]
    assert (gw.tree / "ledger/money.py").read_text() == before  # the working tree is untouched
    rows = gw.read_cypher(
        "MATCH (s:Step {outcome: 'rejected'})-[b:BLOCKED_BY]->(i:Invariant) "
        "RETURN b.kind AS kind, b.hops AS hops, b.path AS path, i.id AS inv")["rows"]
    assert rows == [{"kind": "INVARIANT_BREACH", "hops": 1, "path": [HELPER, TAX], "inv": inv["invariant_id"]}]
    # a rejected edit is never recorded as MODIFIED
    assert gw.read_cypher("MATCH ()-[m:MODIFIED]->() RETURN count(m) AS c")["rows"][0]["c"] == 0


def test_without_an_invariant_the_same_edit_lands(gw):
    r = gw.propose_edit("patcher", HELPER, swap(gw, HELPER, "ROUND_HALF_EVEN", "ROUND_HALF_UP"), "no lock yet", 0)
    assert r["accepted"]
    assert r["dry_run"] == "failed"
    assert "ROUND_HALF_UP" in (gw.tree / "ledger/money.py").read_text()


def test_call_site_fix_is_accepted_and_recorded_as_modified(gw):
    locked(gw)
    r = gw.propose_edit("patcher", CALL_SITE, swap(gw, CALL_SITE, "money.round_money(", "money.round_half_up("),
                        "call site", gw.seq)
    assert r["accepted"], r["message"]
    assert r["dry_run"] == "passed"
    mod = gw.read_cypher("MATCH (st:Step)-[m:MODIFIED]->(s:Symbol) RETURN s.id AS s, m.seq AS seq, "
                         "m.before_hash <> m.after_hash AS changed")["rows"]
    assert mod == [{"s": CALL_SITE, "seq": r["seq"], "changed": True}]
    assert gw.record_test_run("verifier")["failed"] == 0


def test_stale_base_rejects_second_proposal_with_the_same_base_seq(gw):
    base = gw.seq
    fix = swap(gw, CALL_SITE, "money.round_money(", "money.round_half_up(")
    first = gw.propose_edit("patcher", CALL_SITE, fix, "first", base)
    second = gw.propose_edit("rival", CALL_SITE, fix + "\n", "second, same base", base)
    assert first["accepted"] and not second["accepted"] and second["kind"] == "STALE_BASE"
    row = gw.read_cypher("MATCH (a:Step)-[c:CONFLICTS_WITH]->(b:Step) RETURN a.seq AS a, b.seq AS b, "
                         "c.kind AS kind, c.base_seq AS base, c.current_seq AS cur")["rows"][0]
    assert row == {"a": second["seq"], "b": first["seq"], "kind": "STALE_BASE", "base": base, "cur": first["seq"]}
    # re-proposing against the new head is allowed
    third = gw.propose_edit("rival", CALL_SITE, gw.get_source(CALL_SITE)["source"], "rebased", gw.seq)
    assert third["accepted"]


def test_invalid_edit_is_rejected_and_recorded(gw):
    r = gw.propose_edit("patcher", HELPER, "def not_the_same_name(v):\n    return v\n", "oops", 0)
    assert r["kind"] == "INVALID_EDIT"
    r = gw.propose_edit("patcher", HELPER, "def round_money(:\n", "broken", gw.seq)
    assert r["kind"] == "INVALID_EDIT"
    steps = gw.read_cypher("MATCH (s:Step {action: 'propose_edit', outcome: 'rejected'}) RETURN count(s) AS c")
    assert steps["rows"][0]["c"] == 2


@pytest.mark.parametrize("case", ["timeout", "collection failure", "no coverage"])
def test_pending_dry_runs_leave_tree_and_modified_history_intact(gw, monkeypatch, case):
    if case == "no coverage":
        monkeypatch.setattr("blackbox.gateway.queries.guard_plan", lambda *_: {"selected_tests": [], "invariants": []})
        monkeypatch.setattr("blackbox.gateway.run_pytest", lambda *_a, **_kw: pytest.fail("ran empty selection"))
    else:
        assert locked(gw)["locked"]
        if case == "timeout":
            monkeypatch.setattr("blackbox.gateway.DRY_RUN_TIMEOUT", 0.001)
        else:
            (gw.tree / "tests/test_tax.py").write_text("raise RuntimeError('collection failed')\n")
    path = gw.tree / "ledger/money.py"
    before = path.read_bytes()
    r = gw.propose_edit("patcher", HELPER, swap(gw, HELPER, "ROUND_HALF_EVEN", "ROUND_HALF_UP"), "probe", gw.seq)
    assert r["kind"] == "PENDING" and not r["accepted"]
    assert r["dry_run"] == ("no coverage" if case == "no coverage" else "inconclusive")
    assert path.read_bytes() == before and "all passed" not in r["message"]
    assert gw.read_cypher("MATCH (:Step {outcome:'pending'})-[:PROPOSED]->() RETURN count(*) AS n")["rows"] == [{"n": 1}]
    assert gw.read_cypher("MATCH ()-[:MODIFIED]->() RETURN count(*) AS n")["rows"] == [{"n": 0}]


def test_cannot_lock_an_invariant_on_a_failing_test(gw):
    r = gw.lock_invariant("investigator", TAX, "x", "tests/test_lineitem.py::test_line_total_half_cent_rounds_up")
    assert r["locked"] is False
    assert gw.read_cypher("MATCH (i:Invariant) RETURN count(i) AS c")["rows"][0]["c"] == 0
    assert gw.read_cypher("MATCH (s:Step {outcome: 'refused'}) RETURN count(s) AS c")["rows"][0]["c"] == 1


def test_read_cypher_refuses_writes_and_never_changes_the_graph(gw):
    for stmt in ("CREATE (:Evil {id: 'x'})", "MATCH (n:Symbol) SET n.x = 1 RETURN n", "MATCH (n) DETACH DELETE n"):
        with pytest.raises(ToolError):
            gw.read_cypher(stmt)
    assert gw.read_cypher("MATCH (n:Evil) RETURN count(n) AS c")["rows"][0]["c"] == 0
    # keywords inside string literals are fine
    assert gw.read_cypher("RETURN 'CREATE SET' AS s")["rows"] == [{"s": "CREATE SET"}]


def test_read_cypher_caps_rows_and_flags_truncation(gw):
    out = gw.read_cypher("UNWIND range(1, 250) AS i RETURN i")
    assert out["row_count"] == 100 and out["truncated"] is True
    exact = gw.read_cypher("UNWIND range(1, 100) AS i RETURN i")
    assert exact["row_count"] == 100 and exact["truncated"] is False
    small = gw.read_cypher("MATCH (s:Symbol) RETURN s.id AS id")
    assert small["truncated"] is False and small["row_count"] == 48


def test_concurrent_writes_are_serialised_with_gapless_seq(gw):
    errors = []

    def worker(n):
        try:
            for i in range(6):
                gw.record_inspection(f"agent{n}", ["ledger.money.round_money"], f"call {i}")
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)
    threads = [threading.Thread(target=worker, args=(n,)) for n in range(4)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert not errors
    seqs = [r["seq"] for r in gw.read_cypher("MATCH (s:Step) RETURN s.seq AS seq ORDER BY seq")["rows"]]
    assert seqs == list(range(1, 25))
    assert gw.read_cypher("MATCH (a:Agent) RETURN count(a) AS c")["rows"][0]["c"] == 4


def test_unknown_symbol_is_a_tool_error_not_a_step(gw):
    with pytest.raises(ToolError):
        gw.record_inspection("investigator", ["ledger.nope"], "")
    assert gw.seq == 0


def test_blast_radius_lists_tests_and_invariants(gw):
    locked(gw)
    out = gw.blast_radius(HELPER, 3)
    by = {r["symbol"]: r for r in out["symbols"]}
    assert by[HELPER]["hops"] == 0 and by[TAX]["hops"] == 1 and by[CALL_SITE]["hops"] == 1
    assert TAX_TEST in by[TAX]["tests"] and by[TAX]["invariants"]
    assert out["invariants"] == by[TAX]["invariants"]
