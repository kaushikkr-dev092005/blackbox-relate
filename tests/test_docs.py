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


def test_every_preset_query_appears_verbatim_in_the_readme_or_the_query_plans():
    """The README shows the flagship Q2 and the viewer's Q4t; the EXPLAIN document carries the others. Neither may drift from the code."""
    readme = (REPO / "README.md").read_text(encoding="utf-8")
    plans = (REPO / "docs" / "QUERY_PLANS.md").read_text(encoding="utf-8")
    for key, preset in PRESETS.items():
        assert preset["cypher"] in readme or preset["cypher"] in plans, key
    assert PRESETS["Q2"]["cypher"] in readme and PRESETS["Q4t"]["cypher"] in readme


def test_readme_shows_real_output_of_the_trace_commands():
    """The README pastes what the commands print on the committed store; these facts must stay true or the README is regenerated."""
    readme = (REPO / "README.md").read_text(encoding="utf-8")
    for needle in ("planted                recorded    150 events", "BLAME  run=planted", "CLOBBERED [high]", "WASTE  run=planted", "verify: 11/11 runs intact",
                   "pinned head hashes from trace.pins.json: all match", "DIFF  planted  ->  fix-race-replay"):
        assert needle in readme, needle


def test_readme_guides_judges_to_the_evidence_and_every_image_exists():
    readme = (REPO / "README.md").read_text(encoding="utf-8")
    assert "## Judge walkthrough" in readme
    assert "## Investigate your own trace" in readme
    from blackbox.trace.hazards import STALE_READS
    assert STALE_READS.strip() in readme
    for target in re.findall(r"!\[[^\]]*\]\(([^)\s]+)\)", readme):
        if target.startswith("https://github.com/kaushikkr-dev092005/blackbox-relate/actions/"):
            continue   # the CI status badge is served by GitHub
        assert (REPO / target).is_file(), target
    assert "docs/img/workflow-guard-moment.png" in readme and "docs/img/causal-cone.png" in readme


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
    # the site is deployed at the root of GitHub Pages (scripts/build_site.py): there is no /viewer/ folder there
    for url in ("https://kaushikkr-dev092005.github.io/blackbox-relate/incident.html", "https://kaushikkr-dev092005.github.io/blackbox-relate/impact.html", "https://kaushikkr-dev092005.github.io/blackbox-relate/trace.html"):
        assert url in readme, url
    assert "github.io/blackbox-relate/viewer/" not in readme


def test_the_submission_copy_points_judges_at_the_published_incident_page():
    sub = (REPO / "docs" / "SUBMISSION.md").read_text(encoding="utf-8")
    assert "- **Judge entry point** (Which Agent Erased the Fix?, no sign-in): https://kaushikkr-dev092005.github.io/blackbox-relate/incident.html\n" in sub
    assert "github.io/blackbox-relate/viewer/" not in sub
    assert (REPO / "LICENSE").read_text(encoding="utf-8").startswith("MIT License")


# The numbers quoted in docs/DEMO_SCRIPT.md are checked against the store by tests/test_release_claims.py.

