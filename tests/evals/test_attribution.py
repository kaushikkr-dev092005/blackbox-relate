"""The attribution evaluation: its metrics on a hand-computed example, frozen labels, independent oracle, and the published table."""
import json
from pathlib import Path

import pytest

from blackbox.evals import attribution

ROOT = Path(__file__).resolve().parents[2]


def test_metrics_on_a_hand_computed_example():
    pairs = [("loss", "loss"), ("loss", "loss"), ("loss", "no-loss"), ("no-loss", "loss"), ("no-loss", "no-loss"), ("no-loss", "no-loss"),
             ("no-loss", "abstain"), ("loss", "abstain"), ("unknown", "abstain"), ("unknown", "loss")]
    m = attribution.metrics(pairs)
    assert (m["n"], m["tp"], m["fn_missed_loss"], m["fp_false_accusations"], m["tn_verified_negatives"]) == (10, 2, 1, 1, 2)
    assert (m["abstained_on_real_loss"], m["abstained_on_no_loss"], m["correct_abstentions"], m["unsupported_verdicts"]) == (1, 1, 1, 1)
    assert m["precision"] == pytest.approx(2 / 3, abs=1e-3) and m["recall_decided"] == pytest.approx(2 / 3, abs=1e-3)
    assert m["recall_overall"] == 0.5 and m["abstention_rate"] == 0.3 and m["errors"] == 3


def test_an_empty_group_reports_none_instead_of_dividing_by_zero():
    m = attribution.metrics([])
    assert m["n"] == 0 and m["precision"] is None and m["recall_decided"] is None and m["abstention_rate"] is None


def test_the_labels_are_frozen_by_hash(tmp_path):
    cases = tmp_path / "cases.json"
    cases.write_text((ROOT / "evals" / "attribution" / "cases.json").read_text(encoding="utf-8").replace("workers=4", "workers=5", 1), encoding="utf-8")
    with pytest.raises(SystemExit, match="changed after being frozen"):
        attribution.load_cases(cases, ROOT / "evals" / "attribution" / "FROZEN.json")
    assert len(attribution.load_cases()) == json.loads((ROOT / "evals" / "attribution" / "FROZEN.json").read_text())["cases"]


def test_published_results_are_what_the_code_computes_now(tmp_path):
    res = attribution.run(tmp_path)
    assert res["oracle"]["agree"] == res["oracle"]["checked"] >= 20, "every independent oracle must agree with its hand label"
    for name in ("RESULTS.md", "attribution-per-write.json", "attribution-per-write.csv", "attribution-table.json"):
        assert (tmp_path / name).read_text(encoding="utf-8") == (ROOT / "evals" / "attribution" / "results" / name).read_text(encoding="utf-8"), f"{name} is stale: run python -m blackbox eval attribution"


def test_pinned_headline_numbers():
    t = json.loads((ROOT / "evals" / "attribution" / "results" / "attribution-table.json").read_text(encoding="utf-8"))["table"]["ALL"]
    b, s, c = t["blackbox"], t["stale-order"], t["chronological"]
    assert (b["n"], b["tp"], b["fp_false_accusations"], b["fn_missed_loss"], b["tn_verified_negatives"], b["correct_abstentions"], b["errors"]) == (64, 15, 2, 1, 37, 8, 3)
    assert s["fp_false_accusations"] > b["fp_false_accusations"] and c["fp_false_accusations"] > s["fp_false_accusations"]
    assert s["fn_missed_loss"] == 0, "the order rule catches the section move that the content rule misses: reported, not hidden"


def test_the_hard_cases_the_method_gets_wrong_are_in_the_published_table():
    text = (ROOT / "evals" / "attribution" / "results" / "RESULTS.md").read_text(encoding="utf-8")
    assert "hard-reformatted" in text and "ERROR" in text and "hard-moved-section" in text
    assert "## Real captures" in text and "21 writes from real Claude Code sessions" in text
