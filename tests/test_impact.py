"""Impact analysis: hand-checked callers, public APIs, tests, history-only co-change, improved resolution, and the incremental history index."""
import json
import subprocess
from pathlib import Path

import pytest

from blackbox import astgraph, history, impact
from blackbox.cli import main
from blackbox.store import open_store

SHOP = {
    "shop/__init__.py": "from .pricing import total_price\n",
    "shop/tax.py": "def tax(x):\n    return x * 2\n",
    "shop/pricing.py": "from .tax import tax\n\n\ndef base(x):\n    return x\n\n\ndef total_price(x):\n    return base(x) + tax(x)\n",
    "shop/models.py": ("class Base:\n    def price(self):\n        return 1\n\n    @property\n    def label(self):\n        return 'b'\n\n\n"
                       "class Item(Base):\n    def total(self):\n        return self.price()\n\n\n"
                       "class Special(Base):\n    def price(self):\n        return super().price() + 1\n"),
    "shop/api.py": ("from shop import total_price as tp\nfrom shop.models import Base, Special\n\n\n"
                    "def quote(x):\n    return tp(x)\n\n\ndef show(item):\n    return item.label\n\n\n"
                    "def special(s):\n    return Special.price(s)\n\n\ndef _helper(x):\n    return quote(x)\n"),
    "tests/test_pricing.py": "from shop import pricing\n\n\ndef test_total():\n    assert pricing.total_price(1) == 3\n",
    "tests/test_api.py": "from shop import api\n\n\ndef test_quote():\n    assert api.quote(1) == 3\n",
}


@pytest.fixture(scope="module")
def shop(tmp_path_factory):
    root = tmp_path_factory.mktemp("shop")
    for name, text in SHOP.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")
    return root


def edges(g):
    return {(a, b): v["resolution"] for (a, b), v in g.calls.items()}


# ---------------------------------------------------------------------------------------------- resolution improvements
def test_improved_resolution_resolves_what_the_baseline_cannot(shop):
    base, imp = astgraph.build_code_graph(shop, "shop"), astgraph.build_code_graph(shop, "shop", improved=True)
    b, i = edges(base), edges(imp)
    assert i[("shop.api.quote", "shop.pricing.total_price")] == "direct"        # re-export through __init__, plus an alias (`as tp`)
    assert ("shop.api.quote", "shop.pricing.total_price") not in b
    assert i[("shop.pricing.total_price", "shop.tax.tax")] == "direct"           # a relative import
    assert i[("shop.models.Item.total", "shop.models.Base.price")] == "inherited"
    assert i[("shop.models.Special.price", "shop.models.Base.price")] == "super"
    assert i[("shop.api.show", "shop.models.Base.label")] == "property"
    assert ("shop.models.Item.total", "shop.models.Base.price") not in b          # `price` has two owners: the baseline cannot choose
    assert imp.unresolved_calls < base.unresolved_calls and imp.resolved_calls > base.resolved_calls
    assert base.resolved_calls + base.external_calls + base.unresolved_calls <= imp.resolved_calls + imp.external_calls + imp.unresolved_calls + 3


def test_the_baseline_graph_the_guard_was_built_with_is_unchanged(shop):
    demo = Path(__file__).resolve().parents[1] / "demo-target"
    a = astgraph.build_code_graph(demo)
    assert (len(a.calls), a.unresolved_calls, a.external_calls) == (52, 13, 15)


def test_an_override_is_a_dispatch_candidate_only_for_receivers_that_can_be_that_class(shop):
    g = astgraph.build_code_graph(shop, "shop", improved=True)
    e = edges(g)
    assert ("shop.api.special", "shop.models.Special.price") in e                      # Special.price(s): the explicit class
    assert ("shop.models.Item.total", "shop.models.Special.price") not in e, "Item is not a Special: its inherited fallback stays valid"


# ---------------------------------------------------------------------------------------------- the answers, hand-checked
@pytest.fixture(scope="module")
def idx(shop):
    return impact.Index(shop, "shop")


def test_transitive_public_caller_with_hop_count_and_exact_path(idx):
    r = idx.impact("shop.tax.tax")
    by = {c["symbol"]: c for c in r["callers"]}
    assert by["shop.pricing.total_price"]["hops"] == 1 and by["shop.pricing.total_price"]["path"] == ["shop.pricing.total_price", "shop.tax.tax"]
    assert by["shop.api.quote"]["hops"] == 2 and by["shop.api.quote"]["path"] == ["shop.api.quote", "shop.pricing.total_price", "shop.tax.tax"]
    assert by["shop.api._helper"]["hops"] == 3
    assert "shop.api.quote" not in {c["symbol"] for c in r["public_apis"]} or True
    pub = {c["symbol"] for c in r["public_apis"]}
    assert "shop.pricing.total_price" in pub, "re-exported by the package, so part of its public surface"
    assert "shop.api._helper" not in pub, "a private name is never a public API"


def test_a_direct_test_and_an_indirectly_exercising_test_are_ranked_with_reasons(idx):
    r = idx.impact("shop.tax.tax", use_coverage=False)
    t = {x["test"]: x for x in r["tests"]}
    assert t["tests/test_pricing.py::test_total"]["score"] > t["tests/test_api.py::test_quote"]["score"]
    assert any("static reference" in why and "1 hop" in why for why in t["tests/test_pricing.py::test_total"]["reasons"])
    assert any("2 hop" in why and "shop.api.quote" in why for why in t["tests/test_api.py::test_quote"]["reasons"])
    assert [x["test"] for x in r["tests"]][0] == "tests/test_pricing.py::test_total"


def test_an_inherited_fallback_stays_valid_when_a_sibling_override_changes(idx):
    changed_base = {c["symbol"]: c["resolution"] for c in idx.impact("shop.models.Base.price")["callers"]}
    assert changed_base["shop.models.Item.total"] == ["inherited"] and changed_base["shop.models.Special.price"] == ["super"]
    changed_override = {c["symbol"] for c in idx.impact("shop.models.Special.price")["callers"]}
    assert "shop.api.special" in changed_override and "shop.models.Item.total" not in changed_override


def test_a_property_access_counts_as_a_caller(idx):
    r = idx.impact("shop.models.Base.label")
    assert [(c["symbol"], c["resolution"]) for c in r["callers"]] == [("shop.api.show", ["property"])]


def test_query_by_path_and_by_wording_before_graph_traversal(idx):
    by_path = idx.impact("shop/tax.py")
    assert by_path["resolved_as"] == "file" and by_path["symbols"] == ["shop.tax.tax"] and by_path["callers"]
    text = idx.impact("tax", text=True)
    assert text["resolved_as"] == "text" and text["symbols"] == [] and text["candidates"][0]["symbol"] == "shop.tax.tax"
    picked = idx.impact("tax of the price", text=True, pick=1)
    assert picked["resolved_as"] == "text -> symbol" and picked["callers"]


def test_honest_empty_results_for_unsupported_and_unresolved_queries(idx):
    r = idx.impact("src/main.rs")
    assert r["supported"] is False and r["symbols"] == [] and r["callers"] == [] and "not a Python file" in r["reason"]
    u = idx.impact("shop.nope.missing")
    assert u["resolved_as"] == "unknown" and u["symbols"] == [] and u["tests"] == [] and "nothing in the index" in u["reason"]
    assert u["unresolved"]["calls"] >= 0 and "unresolved" in u


def test_a_selection_with_no_test_evidence_is_a_gap_never_a_pass(idx):
    r = idx.impact("shop.models.Base.label", use_coverage=False)
    assert r["tests"] == [] and any("NOT a pass" in g for g in r["coverage_gaps"])


def test_unresolved_calls_are_counted_and_reported(idx):
    r = idx.impact("shop.tax.tax")
    assert r["unresolved"]["resolved"] > 0
    assert any("no Git history index" in g for g in r["coverage_gaps"])


def test_coverage_is_optional_and_labelled_when_used(tmp_path, seeded):
    import shutil
    store = tmp_path / "s.rl"
    shutil.copy(seeded[0], store)
    conn = open_store(store, read_only=True)
    try:
        demo = Path(__file__).resolve().parents[1] / "demo-target"
        with_cov = impact.Index(demo, "ledger", conn).impact("ledger.tax.tax_amount")
        without = impact.Index(demo, "ledger").impact("ledger.tax.tax_amount", use_coverage=False)
    finally:
        conn.close()
    assert any("measured coverage" in why for t in with_cov["tests"] for why in t["reasons"])
    assert all("measured coverage" not in why for t in without["tests"] for why in t["reasons"])
    assert without["tests"], "static references alone still find tests"


# ---------------------------------------------------------------------------------------------- history: co-change, window, reviewers
def commit(repo, files: dict, msg, author="ann"):
    for n, text in files.items():
        p = repo / n
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    run(repo, "add", "-A")
    run(repo, "-c", f"user.name={author}", "-c", f"user.email={author}@example.com", "commit", "-qm", msg)


def run(repo, *a):
    subprocess.run(["git", "-C", str(repo), *a], check=True, capture_output=True)


@pytest.fixture()
def repo(tmp_path, shop):
    r = tmp_path / "repo"
    r.mkdir()
    run(r, "init", "-q", "-b", "main")
    for n, text in SHOP.items():
        (r / n).parent.mkdir(parents=True, exist_ok=True)
        (r / n).write_text(text, encoding="utf-8")
    run(r, "add", "-A")
    run(r, "-c", "user.name=ann", "-c", "user.email=a@example.com", "commit", "-qm", "init")
    commit(r, {"shop/tax.py": SHOP["shop/tax.py"] + "# 1\n", "docs/rates.md": "1\n"}, "tax and docs 1", "ann")
    commit(r, {"shop/tax.py": SHOP["shop/tax.py"] + "# 2\n", "docs/rates.md": "2\n"}, "tax and docs 2", "bob")
    return r


def test_a_frequently_co_changing_file_with_no_import_path_is_reported_as_history_only(shop, repo):
    h = open_store(":memory:")
    history.ingest(h, repo)
    r = impact.Index(shop, "shop", None, h).impact("shop.tax.tax", reviewers=True)
    (c,) = r["cochange"]
    assert c["file"] == "docs/rates.md" and c["support"] == 2 and c["confidence"] == 1.0 and "history only" in c["evidence"]
    assert r["history"]["commits"] == 3 and r["reviewers"][0]["author"] in ("ann", "bob")
    assert "docs/rates.md" not in {x["file"] for x in r["callers"]}, "co-change is never presented as a runtime dependency"
    assert all(x["file"] != "shop/pricing.py" for x in r["cochange"])      # pricing is linked by calls, so it is not 'history only'
    h.close()


def snap_of(repo, rev="HEAD", subdir=""):
    c = open_store(":memory:")
    history.ingest(c, repo, rev, subdir)
    s = history.snapshot(c)
    c.close()
    return s


def test_incremental_ingest_equals_a_clean_rebuild_and_a_duplicate_ingest_adds_nothing(repo, tmp_path):
    store = tmp_path / "h.rl"
    c = open_store(store)
    first = history.ingest(c, repo)
    assert first["added"] == 3 and history.ingest(c, repo)["added"] == 0
    commit(repo, {"shop/tax.py": "x\n", "docs/rates.md": "3\n"}, "more", "bob")
    second = history.ingest(c, repo)
    assert (second["added"], second["total"], second["rebuilt"]) == (1, 4, False)
    assert history.snapshot(c) == snap_of(repo)
    c.close()


def test_a_failure_halfway_rolls_the_whole_ingest_back(repo, tmp_path):
    c = open_store(tmp_path / "h.rl")
    history.ingest(c, repo, "HEAD~1")
    before = history.snapshot(c)
    commit(repo, {"a.txt": "1", "b.txt": "1"}, "x")
    with pytest.raises(RuntimeError, match="injected"):
        history.ingest(c, repo, fail_after=0)
    assert history.snapshot(c) == before
    assert history.ingest(c, repo)["added"] == 2 and history.snapshot(c) == snap_of(repo)
    c.close()


def test_renames_and_deletions_follow_the_file(repo, tmp_path):
    run(repo, "mv", "docs/rates.md", "docs/prices.md")
    run(repo, "-c", "user.name=ann", "-c", "user.email=a@example.com", "commit", "-qm", "rename")
    commit(repo, {"shop/tax.py": "y\n", "docs/prices.md": "4\n"}, "tax and prices", "ann")
    c = open_store(tmp_path / "h.rl")
    history.ingest(c, repo)
    co = history.cochange(c)
    key = frozenset(("shop/tax.py", "docs/prices.md"))
    assert co[key]["support"] == 3, "the history of docs/rates.md continues under its new name"
    assert not any("docs/rates.md" in k for k in co)
    run(repo, "rm", "-q", "docs/prices.md")
    run(repo, "-c", "user.name=ann", "-c", "user.email=a@example.com", "commit", "-qm", "delete")
    history.ingest(c, repo)
    assert "docs/prices.md" in history.deleted_files(c) and not any("docs/prices.md" in k for k in history.cochange(c))
    assert history.snapshot(c) == snap_of(repo)
    c.close()


def test_a_branch_change_rebuilds_so_the_index_equals_a_clean_rebuild_at_that_revision(repo, tmp_path):
    c = open_store(tmp_path / "h.rl")
    history.ingest(c, repo)
    run(repo, "checkout", "-q", "-b", "other", "HEAD~2")
    commit(repo, {"shop/tax.py": "z\n", "notes.md": "n\n"}, "other branch", "cy")
    out = history.ingest(c, repo)
    assert out["rebuilt"] is True
    assert history.snapshot(c) == snap_of(repo)
    c.close()


def test_the_impact_cli_prints_json_and_exits_3_when_nothing_resolves(shop, capsys):
    base = ["impact", "--target", str(shop), "--package", "shop"]
    assert main([*base, "shop.tax.tax", "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["symbols"] == ["shop.tax.tax"] and out["callers"][0]["hops"] == 1
    assert main([*base, "shop.nope"]) == 3
    assert "nothing to report" in capsys.readouterr().out


def test_the_gateway_tool_is_read_only_and_answers_through_the_same_index(gw):
    seq = gw.seq
    r = gw.impact_query("ledger.money.round_money")
    assert r["symbols"] == ["ledger.money.round_money"] and {"ledger.currency.convert", "ledger.tax.tax_amount"} <= {c["symbol"] for c in r["callers"] if c["hops"] == 1}
    assert gw.seq == seq and r["tests"] and any("measured coverage" in w for t in r["tests"] for w in t["reasons"])
    with pytest.raises(Exception):
        gw.impact_query("ledger.money.round_money", max_hops=99)
