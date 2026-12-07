"""docs/QUERIES.md is the cookbook of the Cypher that actually runs: it must not drift from the code."""
import re
from pathlib import Path

from blackbox.trace import blame, diff, fork, hazards, questions, waste

DOC = (Path(__file__).resolve().parents[2] / "docs" / "QUERIES.md").read_text(encoding="utf-8")


def norm(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def test_every_hazard_detector_in_the_cookbook_is_the_code_that_runs():
    blocks = [norm(b) for b in re.findall(r"```cypher\n(.*?)```", DOC, re.S)]
    for name in ("LOOPS", "HALLUCINATIONS"):
        code = norm(getattr(hazards, name))
        assert any(code in b or b in code for b in blocks), f"{name} in the cookbook differs from blackbox/trace/hazards.py"
    # the stale-read query: the cookbook omits the `ORDER BY`/lag columns but must keep every condition
    code = norm(hazards.STALE_READS)
    for clause in ("ed.agent = r.agent AND w.agent <> r.agent AND old.path = out.path", "r.seq < w.seq AND w.seq < ed.seq",
                   "EXISTS { (ed)-[:DERIVED_FROM*1..8]->(r) }"):
        assert clause in code and clause in norm(DOC), clause


def test_cone_queries_in_the_cookbook_use_shortest_not_unbounded_paths():
    assert "SHORTEST 1 (t:Event {id: $id})-[:DERIVED_FROM]->+(a:Event)" in norm(DOC)
    assert "SHORTEST 1 (t:Event {id: $id})<-[:DERIVED_FROM]-+(d:Event)" in norm(DOC)
    assert "SHORTEST 1 (t:Event {id: $id})-[:DERIVED_FROM]->+(a:Event)" in norm(blame.ANCESTORS)
    assert "-[:DERIVED_FROM*]->" not in norm(blame.ANCESTORS + blame.DESCENDANTS + blame.PATH_TO)

def test_waste_fork_diff_and_question_statements_in_the_cookbook_are_the_code_that_runs():
    doc = norm(DOC)
    for name, code in {
        "waste.FINAL_WRITERS": waste.FINAL_WRITERS, "waste.CONTRIBUTING": waste.CONTRIBUTING, "waste.NO_OP_WRITES": waste.NO_OP_WRITES,
        "waste.REDUNDANT_TESTS": waste.REDUNDANT_TESTS, "waste.REVERTED_STEPS": waste.REVERTED_STEPS, "fork.TAINT_CONE": fork.TAINT_CONE,
        "diff.ALIGN": diff.ALIGN, "diff.ADDED": diff.ADDED, "diff.TEST_FLIPS": diff.TEST_FLIPS, "questions.WHO_BROKE_THE_BUILD": questions.WHO_BROKE_THE_BUILD,
    }.items():
        assert norm(code) in doc, f"{name} in docs/QUERIES.md differs from the code"


def test_the_redundant_test_rule_is_documented_the_way_the_query_implements_it():
    doc = norm(DOC)
    assert "the same agent, the same workspace tree, at least three times in total, not necessarily consecutive" in doc
    assert waste.MIN_STREAK == 3
