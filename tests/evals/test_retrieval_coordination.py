"""Evaluations 2 and 3: smoke tiers, hand-computed metrics, leak and contamination detection."""
import json
from pathlib import Path

import pytest

from blackbox import astgraph, claims, impact
from blackbox.evals import coordination, retrieval
from blackbox.store import open_store

ROOT = Path(__file__).resolve().parents[2]


# ---------------------------------------------------------------------------------------------- retrieval
@pytest.fixture()
def tiny(tmp_path):
    (tmp_path / "pkg").mkdir()
    (tmp_path / "tests").mkdir()
    (tmp_path / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "pkg" / "m.py").write_text("def f():\n    return 1\n\n\ndef g():\n    return f()\n", encoding="utf-8")
    (tmp_path / "tests" / "test_m.py").write_text("from pkg import m\n\n\ndef test_f():\n    assert m.f() == 1\n\n\ndef test_g():\n    assert m.g() == 1\n", encoding="utf-8")
    return tmp_path


def test_prf_by_hand():
    assert retrieval.prf(["a", "b", "c"], {"a", "c", "d"}, None) == (2, 3, 3)       # precision 2/3, recall 2/3
    assert retrieval.prf(["a", "b", "c"], {"a", "c", "d"}, 2) == (1, 2, 3)          # budget 2: precision 1/2, recall 1/3


def test_evaluation_on_a_two_function_project_matches_the_hand_computation(tiny):
    graph = astgraph.build_code_graph(tiny, "pkg", improved=True)
    tests = retrieval.collect_tests(tiny)
    assert sorted(tests) == ["tests/test_m.py::test_f", "tests/test_m.py::test_g"]
    oracle = {"pkg.m.f": {"tests/test_m.py::test_f", "tests/test_m.py::test_g"}, "pkg.m.g": {"tests/test_m.py::test_g"}}       # g calls f, so both tests execute f
    res = retrieval.evaluate(tiny, graph, oracle, tests, impact.Index(tiny, "pkg"), k=10)
    assert res["eligible_functions"] == 2
    s, g = res["table"]["static-relate @ natural"], res["table"]["grep @ natural"]
    assert (s["micro_precision"], s["micro_recall"], s["empty_predictions"], s["held_out_misses"]) == (1.0, 1.0, 0, 0)
    assert (g["micro_precision"], g["micro_recall"]) == (1.0, 0.667) and g["macro_recall"] == 0.75 and g["held_out_misses"] == 1
    by = {r["function"]: r for r in res["rows"]}
    assert by["pkg.m.f"]["grep @ x" if False else "grep"] == ["tests/test_m.py::test_f"], "grep cannot see that test_g reaches f through g"
    assert sorted(by["pkg.m.f"]["static-relate"]) == ["tests/test_m.py::test_f", "tests/test_m.py::test_g"]
    assert res["wins_by_f1_at_k"]["static-relate"] == 1 and res["wins_by_f1_at_k"]["ties"] == 1       # on g every predictor ties


def test_a_predictor_contaminated_with_oracle_edges_is_detected(tiny, tmp_path):
    from blackbox.schema import ensure_schema
    store = tmp_path / "oracle.rl"
    conn = open_store(store)
    ensure_schema(conn)
    conn.execute("CREATE (:Symbol {id: 'pkg.m.f'}), (:TestCase {id: 'tests/test_m.py::test_f'})")
    conn.execute("MATCH (t:TestCase), (s:Symbol) CREATE (t)-[:COVERS]->(s)")
    contaminated = impact.Index(tiny, "pkg", conn)
    conn.close()
    graph = astgraph.build_code_graph(tiny, "pkg", improved=True)
    with pytest.raises(retrieval.Contamination, match="oracle must stay out"):
        retrieval.evaluate(tiny, graph, {"pkg.m.f": {"tests/test_m.py::test_f"}}, retrieval.collect_tests(tiny), contaminated)
    clean = impact.Index(tiny, "pkg")
    retrieval.guard_against_oracle(clean)                        # a predictor built without coverage passes


def test_the_predictors_and_the_oracle_are_separate_code_paths():
    import inspect
    src = inspect.getsource(retrieval.predict_static) + inspect.getsource(retrieval.predict_grep) + inspect.getsource(retrieval.predict_vector)
    assert "oracle" not in src.replace("guard_against_oracle", "").lower() and "COVERS" not in src


def test_retrieval_smoke_tier_matches_the_published_results(tmp_path):
    res = retrieval.smoke(tmp_path)
    assert res["eligible_functions"] == 41 and res["candidate_tests"] == 40
    for name in ("RESULTS.md", "retrieval-per-function.json", "retrieval-per-function.csv"):
        stable = lambda s: "\n".join(l for l in s.replace("\r\n", "\n").splitlines() if not l.startswith("Runtime over"))   # wall-clock time differs per run  # noqa: E731
        assert stable((tmp_path / name).read_text(encoding="utf-8")) == stable((ROOT / "evals" / "retrieval" / "smoke" / name).read_text(encoding="utf-8")), name
    t = res["table"]
    assert t["static-relate @ top-k"]["micro_precision"] >= 0.99 and t["static-relate @ natural"]["micro_recall"] > t["grep @ natural"]["micro_recall"]
    assert t["grep @ natural"]["micro_precision"] >= t["static-relate @ natural"]["micro_precision"], "grep is at least as precise as static-relate here: reported, not hidden"


# ---------------------------------------------------------------------------------------------- coordination
def test_no_future_commit_reaches_the_co_change_model():
    commits = [{"id": format(i, "x").ljust(40, "a"), "files": ["a.py", "b.py"], "at": i} for i in range(10)]
    model = coordination.learn(commits[:8])
    seen = {s for v in model.values() for s in v["commits"]}
    assert seen <= {c["id"][:10] for c in commits[:8]} and not seen & {c["id"][:10] for c in commits[8:]}
    assert model[frozenset(("a.py", "b.py"))]["support"] == 8


def test_coordination_smoke_tier_has_zero_leaks_and_the_expected_policy_ordering(tmp_path):
    r = coordination.smoke(tmp_path)
    assert r["leaked_future_commits"] == 0 and r["positives"] == 4 == r["negatives"]
    p = r["policies"]
    assert p["same-file"]["flagged_positives"] == 0 and p["same-directory"]["false_positive_rate"] == 1.0, "every pair shares a folder: same-directory flags everything"
    assert p["graph-only"]["flagged_positives"] == 1 and p["graph-only"]["flagged_negatives"] == 0
    assert p["combined"]["flagged_positives"] >= p["graph-only"]["flagged_positives"] and p["combined"]["flagged_positives"] >= p["co-change-only"]["flagged_positives"]
    assert (tmp_path / "coordination-per-pair.csv").exists() and "Not measured" in (tmp_path / "RESULTS.md").read_text(encoding="utf-8")
    assert json.loads((tmp_path / "coordination-summary.json").read_text())[0]["latency"]["n"] == 8


def test_positive_and_negative_pairs_are_disjoint_and_sampling_is_seeded():
    evalc = [{"id": f"{i}", "files": f, "at": i} for i, f in enumerate([["a", "b"], ["a", "c"], ["d", "e"], ["f", "g", "h"]])]
    existing = set("abcdefgh")
    p1, n1, ex = coordination.sample_pairs(evalc, existing, 7)
    p2, n2, _ = coordination.sample_pairs(evalc, existing, 7)
    assert (p1, n1) == (p2, n2) and not {frozenset(x) for x in p1} & {frozenset(x) for x in n1}
    assert len(p1) == 6 and len(n1) == 6 and ex["task_commits"] == 4
    p3, n3, _ = coordination.sample_pairs(evalc, existing, 8)
    assert p3 == p1 and n3 != n1, "the seed changes only the negatives"
    assert coordination.sample_pairs(evalc, {"a", "b"}, 7)[2]["pairs_with_a_file_missing_at_the_pinned_revision"] > 0


# ---------------------------------------------------------------------------------------------- the published full runs are internally consistent
def test_published_coordination_results_are_consistent_with_their_raw_rows():
    import csv
    res = ROOT / "evals" / "coordination" / "results"
    summary = json.loads((res / "coordination-summary.json").read_text(encoding="utf-8"))
    assert [r["repo"] for r in summary] == ["flask", "requests", "relate", "got"]
    rows = list(csv.DictReader(open(res / "coordination-per-pair.csv", encoding="utf-8")))
    for r in summary:
        assert r["leaked_future_commits"] == 0 and r["train_commits"] + r["eval_commits"] == r["commits"] and r["sha"] and r["license"]
        mine = [x for x in rows if x["repo"] == r["repo"]]
        for pol, p in r["policies"].items():
            pos = [x for x in mine if x["policy"] == pol and x["kind"] == "positive" and x["flagged"] != ""]
            neg = [x for x in mine if x["policy"] == pol and x["kind"] == "negative" and x["flagged"] != ""]
            assert (sum(x["flagged"] == "1" for x in pos), len(pos)) == (p["flagged_positives"], p["positives_judged"]), (r["repo"], pol)
            assert (sum(x["flagged"] == "1" for x in neg), len(neg)) == (p["flagged_negatives"], p["negatives_judged"]), (r["repo"], pol)
    assert summary[0]["graph_supported"] and summary[1]["graph_supported"] and not summary[2]["graph_supported"] and not summary[3]["graph_supported"]
    assert all(r["policies"]["graph-only"]["recall"] is None for r in summary[2:]), "graph-only is reported as unavailable for the non-Python repositories, not as zero"
    text = (res / "RESULTS.md").read_text(encoding="utf-8")
    assert "Breakage" in text and "was not run" in text and "Where the simpler policy wins" in text


def test_published_httpx_results_use_413_eligible_functions_and_do_not_claim_a_win_that_the_numbers_do_not_show():
    res = ROOT / "evals" / "retrieval" / "results"
    data = json.loads((res / "retrieval-per-function.json").read_text(encoding="utf-8"))
    assert "e347fb5e9" in data["meta"]["subject"] and len(data["rows"]) == 413
    text = (res / "RESULTS.md").read_text(encoding="utf-8")
    assert "**413**" in text and "lexical" in text and "Oracle size per function" in text
    assert (res / "environment.txt").exists() and (ROOT / "evals" / "retrieval" / "results-first-run" / "RESULTS.md").exists()
    first = (ROOT / "evals" / "retrieval" / "results-first-run" / "RESULTS.md").read_text(encoding="utf-8")
    assert "| static-relate @ natural | 0.625 | 0.0 |" in first, "the first run is published unchanged"
    from blackbox.evals import retrieval as r
    rows = data["rows"]
    tp = sum(len(set(x["static-relate"]) & set(x["oracle"])) for x in rows)
    assert tp / sum(len(x["static-relate"]) for x in rows) == pytest.approx(0.504, abs=0.001)         # micro precision at natural size, recomputed from the raw rows
    assert r.METHODS[0] == "static-relate"
