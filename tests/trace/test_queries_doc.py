"""docs/QUERIES.md is the cookbook of the Cypher that actually runs: it must not drift from the code."""
import re
from pathlib import Path

from blackbox.trace import blame, hazards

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