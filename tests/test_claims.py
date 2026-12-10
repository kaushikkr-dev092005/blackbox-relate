"""Pre-edit coordination: session-scoped claims, the four decisions, durable decision events, leases and stale tokens."""
import hashlib
import json
import subprocess
import threading
from pathlib import Path

import pytest

from blackbox import claims
from blackbox.cli import main
from blackbox.gateway import ToolError
from blackbox.timeline import print_timeline
from tests.conftest import swap

MONEY, LINEITEM, REPORT = "ledger/money.py", "ledger/lineitem.py", "ledger/report.py"
CURRENCY, DATES = "ledger/currency.py", "ledger/dates.py"


class Clock:
    def __init__(self):
        self.t = 1_800_000_000.0

    def __call__(self):
        return self.t


@pytest.fixture()
def cg(gw):
    gw.clock = Clock()
    gw.set_cochange({}, None)                    # history supplied by the test that needs it
    return gw


def tree_digest(tree: Path) -> str:
    h = hashlib.sha256()
    for p in sorted(tree.rglob("*.py")):
        if "__pycache__" not in p.parts:
            h.update(p.relative_to(tree).as_posix().encode() + p.read_bytes())
    return h.hexdigest()


# ---------------------------------------------------------------------------------------------- atomic grants
def test_two_conflicting_exclusive_grants_cannot_both_commit_even_when_racing(cg):
    results, barrier = [], threading.Barrier(2)

    def go(session):
        barrier.wait()
        results.append(cg.claim_files(session, [MONEY], request_id=f"r-{session}"))
    threads = [threading.Thread(target=go, args=(s,)) for s in ("alice", "bob")]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(r["granted"] for r in results) == [False, True]
    holders = cg._db(lambda c: [r.data() for r in c.execute("MATCH (c:Claim {state: 'active', path: $p}) RETURN c.session AS s", {"p": MONEY}).fetchall()])
    assert len(holders) == 1


def test_the_database_itself_refuses_a_second_active_claim_on_a_path(cg):
    """Not only the gateway lock: the unique ActiveClaim id is the constraint that backs the exclusivity."""
    cg._db(lambda c: c.execute("CREATE (:ActiveClaim {id: 'ledger/x.py', claim_id: 'a'})"))
    with pytest.raises(Exception, match="(?i)unique|constraint|already exists"):
        cg._db(lambda c: c.execute("CREATE (:ActiveClaim {id: 'ledger/x.py', claim_id: 'b'})"))


def test_independent_files_are_both_granted(cg):
    a, b = cg.claim_files("alice", [MONEY]), cg.claim_files("bob", [DATES])
    assert a["granted"] and b["granted"]


def test_an_overlapping_claim_is_all_or_nothing(cg):
    assert cg.claim_files("alice", [MONEY, LINEITEM])["granted"]
    r = cg.claim_files("bob", [LINEITEM, DATES])
    assert not r["granted"] and r["decision"] == "hold" and [h["path"] for h in r["held_by"]] == [LINEITEM]
    assert cg.claim_files("carol", [DATES])["granted"], "bob's refused request must not have kept ledger/dates.py"


def test_a_failed_transaction_leaves_no_claim_and_no_step(cg):
    seq = cg.seq
    with pytest.raises(RuntimeError, match="injected"):
        cg.claim_files("alice", [MONEY, DATES], request_id="boom", _fail_after=1)
    assert cg.seq == seq
    assert cg._db(lambda c: c.execute("MATCH (c:Claim) RETURN count(c) AS n").single()["n"]) == 0
    assert cg._db(lambda c: c.execute("MATCH (a:ActiveClaim) RETURN count(a) AS n").single()["n"]) == 0
    assert cg.claim_files("bob", [MONEY, DATES], request_id="after")["granted"]


# ---------------------------------------------------------------------------------------------- retries, leases, tokens
def test_a_retry_with_the_same_request_id_returns_the_same_claim_and_adds_no_step(cg):
    first = cg.claim_files("alice", [MONEY], request_id="r1")
    seq = cg.seq
    again = cg.claim_files("alice", [MONEY], request_id="r1")
    assert again["retry"] is True and again["claims"] == first["claims"] and cg.seq == seq
    assert cg._db(lambda c: c.execute("MATCH (c:Claim) RETURN count(c) AS n").single()["n"]) == 1
    assert "belongs to another session" in cg.claim_files("bob", [DATES], request_id="r1")["error"]


def test_an_expired_lease_is_reaped_and_the_path_can_be_claimed(cg):
    cg.claim_files("alice", [MONEY], ttl_seconds=10)
    cg.clock.t += 11
    r = cg.claim_files("bob", [MONEY])
    assert r["granted"] and r["expired_before"]
    state = cg._db(lambda c: c.execute("MATCH (c:Claim {session: 'alice'}) RETURN c.state AS s, c.ended_reason AS why").single().data())
    assert state == {"s": "expired", "why": "lease expired"}


def test_an_abandoned_session_recovers_and_its_late_release_cannot_clear_the_new_claim(cg):
    old = cg.claim_files("alice", [MONEY], ttl_seconds=10)["claims"][0]
    cg.clock.t += 60                                               # alice's process died; nobody called release
    assert cg.check_edit("bob", MONEY)["decision"] == "allow"
    new = cg.claim_files("bob", [MONEY])["claims"][0]
    late = cg.release_claim("alice", MONEY, old["token"])
    assert late["released"] is False and "stale or foreign token" in late["reason"]
    assert cg.check_edit("carol", MONEY)["decision"] == "hold", "bob's newer claim must still be active"
    assert cg.release_claim("bob", MONEY, new["token"], "verified")["released"] is True


def test_a_delayed_release_with_an_old_token_never_clears_a_newer_claim(cg):
    t1 = cg.claim_files("alice", [MONEY])["claims"][0]["token"]
    assert cg.release_claim("alice", MONEY, t1, "handoff")["released"]
    cg.claim_files("bob", [MONEY])
    r = cg.release_claim("alice", MONEY, t1)
    assert r["released"] is False
    assert cg.check_edit("carol", MONEY)["decision"] == "hold"


def test_renewing_extends_the_lease_and_a_wrong_token_does_not(cg):
    c = cg.claim_files("alice", [MONEY], ttl_seconds=10)["claims"][0]
    cg.clock.t += 8
    assert cg.renew_claim("alice", MONEY, c["token"], 10)["renewed"]
    cg.clock.t += 8                                               # 16 s after the grant: alive only because of the renewal
    assert cg.check_edit("bob", MONEY)["decision"] == "hold"
    assert cg.renew_claim("alice", MONEY, "nope", 10)["renewed"] is False
    cg.clock.t += 20
    assert cg.renew_claim("alice", MONEY, c["token"], 10)["renewed"] is False        # expired: claim again


def test_a_claim_stays_active_across_related_edits_until_it_is_released(cg):
    cg.claim_files("alice", [MONEY, LINEITEM], ttl_seconds=3600)
    for f in (MONEY, LINEITEM, MONEY):
        r = cg.check_edit("alice", f)
        assert r["decision"] == "allow" and r["owned"] is True
    assert cg.check_edit("bob", LINEITEM)["decision"] == "hold"
    assert cg.end_session("alice", "handoff")["released"] == [LINEITEM, MONEY]
    assert cg.check_edit("bob", LINEITEM)["decision"] == "allow"


# ---------------------------------------------------------------------------------------------- the four decisions
def test_direct_conflict_is_a_hold_that_leaves_the_workspace_untouched(cg):
    cg.claim_files("alice", [MONEY])
    before = tree_digest(cg.tree)
    r = cg.check_edit("bob", MONEY)
    assert (r["decision"], r["direct"], r["coupling"]) == ("hold", True, None) and r["conflicts"][0]["session"] == "alice"
    assert "Do not edit ledger/money.py" in r["next_action"] and r["policy"] == "claims-policy/1"
    held = cg.propose_edit("bob", "ledger.money.round_money", swap(cg, "ledger.money.round_money", "ROUND_HALF_EVEN", "ROUND_HALF_UP"), "try", cg.seq)
    assert held["accepted"] is False and held["kind"] == "CLAIM_HELD" and "alice" in held["message"]
    assert tree_digest(cg.tree) == before
    assert cg.read_cypher("MATCH ()-[m:MODIFIED]->() RETURN count(m) AS c")["rows"][0]["c"] == 0


def test_the_holder_can_edit_through_the_gateway(cg):
    cg.claim_files("alice", [LINEITEM])
    r = cg.propose_edit("alice", "ledger.lineitem.line_total", swap(cg, "ledger.lineitem.line_total", "money.round_money(", "money.round_half_up("), "mine", cg.seq)
    assert r.get("kind") != "CLAIM_HELD"


def test_a_graph_coupled_pair_with_no_shared_filename_is_advised_with_the_import_as_evidence(cg):
    cg.claim_files("alice", [MONEY])
    r = cg.check_edit("bob", LINEITEM)
    assert r["decision"] == "advise" and r["coupling"] == "static" and r["direct"] is False
    (c,) = r["conflicts"]
    assert (c["session"], c["path"], c["hops"], c["kind"]) == ("alice", MONEY, 1, "static")
    assert LINEITEM in c["edges"][0]["evidence"] and "ledger.money" in c["edges"][0]["evidence"]
    assert r["tests"] and all(t.startswith("tests/") for t in r["tests"])
    assert "alice" in r["next_action"] and r["next_action"] in r["explanation"]


def test_two_hop_paths_carry_evidence_for_each_hop_and_can_be_re_walked(cg):
    cg.claim_files("alice", [MONEY])
    r = cg.check_edit("bob", REPORT)
    assert r["decision"] == "advise"
    c = r["conflicts"][0]
    assert 1 <= c["hops"] <= 2 and len(c["edges"]) == c["hops"] and all(h["evidence"] for h in c["edges"])
    assert claims.rewalk(r, cg.coupling()) is True
    forged = json.loads(json.dumps(r))
    forged["conflicts"][0]["edges"][0]["to"] = DATES
    assert claims.rewalk(forged, cg.coupling()) is False


def test_nothing_nearby_is_allowed(cg):
    cg.claim_files("alice", [DATES])
    assert cg.check_edit("bob", "ledger/tax.py")["decision"] == "allow"


def test_missing_coverage_is_insufficient_evidence_not_allow(cg):
    cg.claim_files("alice", ["docs/notes.md"])
    r = cg.check_edit("bob", MONEY)
    assert r["decision"] == "insufficient" and any("not in the file index" in g for g in r["gaps"])
    r2 = cg.check_edit("bob", "scripts/other.sh")
    assert r2["decision"] == "insufficient" and r2["indexed"] is False
    assert cg.check_edit("carol", "scripts/other.sh")["decision"] == "insufficient"          # alice's claim cannot be ruled out
    cg.end_session("alice")
    assert cg.check_edit("bob", "scripts/other.sh")["decision"] == "allow"                  # nothing is claimed, so nothing can conflict


def test_historical_co_change_is_probabilistic_and_needs_support(cg, tmp_path):
    repo = tmp_path / "hist"
    (repo / "ledger").mkdir(parents=True)

    def commit(files, msg):
        for f in files:
            (repo / f).write_text(msg + f, encoding="utf-8")
        subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", msg], check=True, capture_output=True)
    cg.claim_files("alice", [CURRENCY])
    # a file with no static relation to currency.py within two hops, so only history could couple it
    weak_file = next(f for f in sorted(cg.coupling().files) if f not in (CURRENCY, DATES) and f.endswith(".py") and cg.check_edit("probe", f)["decision"] == "allow")
    cg.end_session("alice")
    subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True, capture_output=True)
    commit([CURRENCY, DATES], "one")
    commit([CURRENCY, DATES], "two")
    commit([CURRENCY, weak_file], "three")           # a single co-change: weak
    cg.set_cochange(claims.cochange_from_git(repo), None)
    cg.claim_files("alice", [CURRENCY])
    strong = cg.check_edit("bob", DATES)
    assert (strong["decision"], strong["coupling"]) == ("advise", "probabilistic")
    assert "changed together in 2 commits" in strong["conflicts"][0]["edges"][0]["evidence"]
    weak = cg.check_edit("bob", weak_file)            # support 1: below the threshold, so a missed (or absent) coupling
    assert weak["decision"] == "allow"


def test_cochange_uses_only_commits_before_the_cutoff(tmp_path):
    repo = tmp_path / "h"
    repo.mkdir()
    subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True, capture_output=True)
    shas = []
    for i in range(4):
        for f in ("a.py", "b.py"):
            (repo / f).write_text(f"{i}{f}")
        subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", str(i)], check=True, capture_output=True)
        shas.append(subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip())
    full = claims.cochange_from_git(repo)
    cut = claims.cochange_from_git(repo, until=shas[1])
    key = frozenset(("a.py", "b.py"))
    assert full[key]["support"] == 4 and cut[key]["support"] == 2
    assert not set(cut[key]["commits"]) & {s[:10] for s in shas[2:]}, "a later commit leaked into the history before the cut-off"


# ---------------------------------------------------------------------------------------------- durable, rewindable, visible
def test_decisions_are_durable_events_with_the_policy_version(cg):
    cg.claim_files("alice", [MONEY])
    r = cg.check_edit("bob", LINEITEM)
    row = cg.read_cypher("MATCH (st:Step {id: $sid})-[:DECIDED]->(d:ClaimDecision) RETURN st.action AS action, st.outcome AS outcome, d.policy AS policy, d.payload AS payload",
                         {"sid": r["step_id"]})["rows"][0]
    assert (row["action"], row["outcome"], row["policy"]) == ("check_edit", "advise", "claims-policy/1")
    assert json.loads(row["payload"])["explanation"] == r["explanation"]


def test_a_reviewer_can_rewind_to_see_which_claims_were_active(cg, capsys):
    a = cg.claim_files("alice", [MONEY], ttl_seconds=1000)
    seq_claimed = a["seq"]
    cg.check_edit("bob", LINEITEM)
    seq_checked = cg.seq
    cg.release_claim("alice", MONEY, a["claims"][0]["token"], "verified")
    seq_released = cg.seq
    names = lambda s: [c["path"] for c in cg.claims_status(s)["claims"]]  # noqa: E731
    assert names(seq_claimed - 1) == [] and names(seq_claimed) == [MONEY] and names(seq_checked) == [MONEY] and names(seq_released) == []
    store = cg.store_path
    cg.close()
    assert print_timeline(store, up_to=seq_checked) == 0
    out = capsys.readouterr().out
    assert "claim decision: #" in out and "bob -> ledger/lineitem.py: advise" in out and f"claims active as of seq {seq_checked}: ledger/money.py held by alice" in out
    assert print_timeline(store, up_to=seq_released) == 0
    assert "claims active" not in capsys.readouterr().out


def test_status_says_what_is_and_is_not_enforceable(cg):
    s = cg.claims_status()
    assert any("propose_edit" in x for x in s["enforcement"]["enforced"]) and any("direct filesystem writes" in x for x in s["enforcement"]["not_enforceable"])
    assert s["policy"] == "claims-policy/1"


def test_bad_input_is_refused_before_anything_is_written(cg):
    seq = cg.seq
    for bad in (["../etc/passwd"], ["/abs/path.py"], [], ["a b.py"]):
        with pytest.raises(ToolError):
            cg.claim_files("alice", bad)
    with pytest.raises(ToolError):
        cg.claim_files("Bad Name", [MONEY])
    with pytest.raises(ToolError):
        cg.claim_files("alice", [MONEY], ttl_seconds=0)
    assert cg.seq == seq


def test_the_original_invariant_guard_is_unchanged_by_claims(cg):
    inv = cg.lock_invariant("investigator", "ledger.tax.tax_amount", "half-even", "tests/test_tax.py::test_tax_rounds_half_even_on_exact_half_cent")
    assert inv["locked"]
    r = cg.propose_edit("patcher", "ledger.money.round_money", swap(cg, "ledger.money.round_money", "ROUND_HALF_EVEN", "ROUND_HALF_UP"), "obvious", cg.seq)
    assert not r["accepted"] and r["kind"] == "INVARIANT_BREACH"


def test_claims_cli_exit_codes(tmp_path, seeded, capsys):
    import shutil
    store, tree = tmp_path / "s.rl", tmp_path / "t"
    shutil.copy(seeded[0], store)
    shutil.copytree(Path(__file__).resolve().parents[1] / "demo-target", tree, ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"))
    base = ["--store", str(store), "--target", str(tree)]
    assert main(["claims", "claim", *base, "--session", "alice", "--paths", MONEY]) == 0
    token = json.loads(capsys.readouterr().out)["claims"][0]["token"]
    assert main(["claims", "check", *base, "--session", "bob", "--path", MONEY]) == 3
    assert "HOLD (claims-policy/1)" in capsys.readouterr().out
    assert main(["claims", "check", *base, "--session", "bob", "--path", LINEITEM]) == 0          # advise exits 0: it is advice
    assert "static coupling" in capsys.readouterr().out
    assert main(["claims", "release", *base, "--session", "alice", "--paths", MONEY, "--token", "wrong"]) == 3
    capsys.readouterr()
    assert main(["claims", "release", *base, "--session", "alice", "--paths", MONEY, "--token", token]) == 0
    capsys.readouterr()
    assert main(["claims", "status", *base]) == 0
    assert json.loads(capsys.readouterr().out)["claims"] == []


def test_the_capture_tools_through_the_gateway_carry_tokens_and_obey_claims(cg, tmp_path):
    cg.capture_log = tmp_path / "cap.jsonl"
    r = cg.read_file("alice", MONEY)
    cg.claim_files("bob", [MONEY])
    before = tree_digest(cg.tree)
    with pytest.raises(ToolError, match="CLAIM_HELD"):
        cg.edit_file("alice", MONEY, r["content"] + "# x\n", r["token"])
    assert tree_digest(cg.tree) == before, "a refused edit must write nothing"
    out = cg.edit_file("bob", MONEY, r["content"] + "# mine\n", r["token"])
    assert out["version"] == 1 and out["head_before"]["version"] == 0
    with pytest.raises(ToolError, match="matches no version"):
        cg.edit_file("bob", MONEY, "x\n", "ledger/money.py@v0:000000000000")
