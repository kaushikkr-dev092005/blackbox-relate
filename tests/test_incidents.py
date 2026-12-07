"""The synthetic incidents must stay synthetic and INC-001 must not borrow the demo's identifiers."""
import re
from pathlib import Path

from blackbox.astgraph import build_code_graph
from blackbox.incidents import INCIDENTS, incident_rows

REPO = Path(__file__).resolve().parents[1]


def test_every_incident_is_labelled_synthetic():
    rows = incident_rows()
    assert len(rows) == len(INCIDENTS) == 12 and all(r["synthetic"] is True for r in rows)


def test_inc_001_shares_no_identifier_with_the_demo_target():
    graph = build_code_graph(REPO / "demo-target")
    identifiers = set()
    for s in graph.symbols:
        identifiers.update(part.lower() for part in s.qname.split("."))
    identifiers.update(Path(f).stem for f in graph.files)
    identifiers -= {"ledger", "__init__"}  # package name handled below
    (row,) = [r for r in incident_rows() if r["id"] == "INC-001"]
    text = " ".join([row["title"], row["signature"], row["fix_summary"]]).lower()
    words = set(re.findall(r"[a-z0-9_]+", text))
    assert not (words & identifiers), sorted(words & identifiers)
    assert "ledger" not in words
    # and it names a different module and function than the one that fails in the demo
    assert "shipping_fee" in words and "line_total" not in words


def test_inc_001_is_the_same_failure_pattern_in_words_of_its_own():
    (row,) = [r for r in incident_rows() if r["id"] == "INC-001"]
    assert row["kind"] == "rounding" and "half" in row["signature"].lower() and "assertionerror" in row["signature"].lower()
