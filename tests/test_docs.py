"""The README is generated from code; these tests keep it honest."""
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))

from blackbox.queries import PRESETS  # noqa: E402


def test_readme_is_up_to_date_with_the_code_and_the_recording():
    import build_readme
    assert (REPO / "README.md").read_text(encoding="utf-8") == build_readme.render(), "run: python scripts/build_readme.py"


def test_every_preset_query_appears_verbatim_in_the_readme():
    readme = (REPO / "README.md").read_text(encoding="utf-8")
    for key, preset in PRESETS.items():
        assert preset["cypher"] in readme, key


def test_readme_follows_the_official_template_headings_in_order():
    readme = (REPO / "README.md").read_text(encoding="utf-8")
    heads = [h for h in re.findall(r"^## (.+)$", readme, re.M)]
    order = ["Use case", "How it uses Relate", "Setup and run", "Where the data lives"]
    positions = [heads.index(h) for h in order]
    assert positions == sorted(positions)
    assert readme.splitlines()[0] == "# Blackbox.relate"
    for needle in ("- **Mode:**", "- **Why this mode:**", "- **What the graph models**"):
        assert needle in readme


def test_readme_links_to_files_that_exist():
    readme = (REPO / "README.md").read_text(encoding="utf-8")
    for target in re.findall(r"\]\((?!https?://|#)([^)\s]+)\)", readme):
        assert (REPO / target.split("#")[0]).exists(), target


def test_readme_states_the_things_a_judge_must_not_be_misled_about():
    readme = (REPO / "README.md").read_text(encoding="utf-8").lower()
    for must in ("no llm, no api key", "synthetic", "one transactional writer", "exact scan", "only chrome was tested",
                 "cannot be opened directly in the browser", "`stale_base` is tested, not shown", "storage locked"):
        assert must in readme, must
    for banned in ("drag a `.rl`", "concurrent writes to one file work", "semantic understanding is proven"):
        assert banned not in readme, banned


def test_live_url_and_license_are_present():
    readme = (REPO / "README.md").read_text(encoding="utf-8")
    assert "https://kaushikkr-dev092005.github.io/blackbox-relate/" in readme
    assert (REPO / "LICENSE").read_text(encoding="utf-8").startswith("MIT License")
