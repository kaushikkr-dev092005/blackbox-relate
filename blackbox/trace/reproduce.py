"""Reproduce one choice of the incident view from a clean checkout, in an isolated store.

    python -m blackbox reproduce both

records the planted run for real (real file operations, real `pytest`), forks it at the committed fork point, marks the same steps
wrong, taints their descendant cone, and replays only that cone, exactly as `scripts/build_trace_store.py` did for the committed
store. It writes to a temporary store that is deleted afterwards (or to `--store`), so it never touches `stores/trace.rl`.

Names are never reused: if `fix-race` already exists in the target store (the committed fixture has it) the new fork is
`fix-race-2`, and an interrupted earlier attempt is simply skipped over. Each step is its own transaction, so a failure
leaves the store consistent, never half a fork.
"""
from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

from blackbox.store import open_store
from blackbox.trace import fork, incident, replay, verify
from blackbox.trace.recorder import record
from blackbox.trace.scenarios import SCENARIOS

ROOT = Path(__file__).resolve().parents[2]
COMMITTED = ROOT / "stores" / "trace.rl"


def _tx(conn, fn):
    conn.autocommit = False
    try:
        out = fn()
        conn.commit()
        return out
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.autocommit = True


def _free_names(conn, fork_name: str) -> tuple[str, str]:
    taken = {r["id"] for r in (x.data() for x in conn.execute("MATCH (r:Run) RETURN r.id AS id").fetchall())}
    for n in range(1, 1000):
        suffix = "" if n == 1 else f"-{n}"
        if f"{fork_name}{suffix}" not in taken and f"{fork_name}{suffix}-replay" not in taken:
            return f"{fork_name}{suffix}", f"{fork_name}{suffix}-replay"
    raise RuntimeError("no free run name")


def reproduce(choice_id: str, store: str | Path | None = None) -> dict:
    choice = next((c for c in incident.CHOICES if c["id"] == choice_id), None)
    if choice is None:
        raise ValueError(f"unknown choice {choice_id!r}; choose one of {', '.join(c['id'] for c in incident.CHOICES)}")
    scratch = None
    if store is None:
        scratch = Path(tempfile.mkdtemp(prefix="bbx-reproduce-"))
        store = scratch / "repro.rl"
    store = Path(store)
    try:
        conn = open_store(store)
        try:
            have = conn.execute("MATCH (r:Run {id: $r}) RETURN r.kind AS kind", {"r": incident.RUN}).fetchone()
        finally:
            conn.close()
        if have is None:
            record(SCENARIOS["planted"](), incident.RUN, store, kind="recorded")
        conn = open_store(store)
        try:
            names = None
            if choice["replay"]:
                fork_name, at, steps = incident.COUNTERFACTUALS[choice_id]
                fork_name = incident.COUNTERFACTUALS[choice_id][0]
                fork_run, replay_run = _free_names(conn, fork_name)
                scenario = SCENARIOS["planted"]()
                _tx(conn, lambda: fork.fork_run(conn, incident.RUN, fork_run, at))
                for step in steps:
                    _tx(conn, lambda s=step: fork.intervene(conn, fork_run, f"step:{s}", mark_wrong=True))
                taint = _tx(conn, lambda: fork.taint(conn, fork_run))
                result = replay.replay(conn, scenario, fork_run, "scripted")
                _tx(conn, lambda: replay.commit_replay(conn, result, fork_run, replay_run, incident.RUN, at))
                names = (fork_run, replay_run)
            used = {**choice, "fork": names[0] if names else None, "replay": names[1] if names else None}
            summary = incident.summarise(conn, used)
            reports = verify.verify_store(conn, runs=[incident.RUN] + ([names[1]] if names else []))
            summary["intact"] = all(r.ok for r in reports)
            summary["store"] = str(store) if scratch is None else "<temporary store, deleted afterwards>"
            summary["names"] = list(names) if names else []
            summary["tainted"] = taint if names else None
        finally:
            conn.close()
        summary["matches_committed"] = compare_with_committed(summary, choice)
        return summary
    finally:
        if scratch is not None:
            shutil.rmtree(scratch, ignore_errors=True)


def compare_with_committed(summary: dict, choice: dict) -> bool | None:
    """Does the fresh result equal the committed fixture's? None when there is no committed store (or no such run)."""
    if not COMMITTED.exists():
        return None
    conn = open_store(COMMITTED, read_only=True)
    try:
        want = incident.summarise(conn, choice)
    finally:
        conn.close()
    keys = ["failing", "failures", "tests"] + (["flips", "counts"] if choice["replay"] else [])
    return all(summary[k] == want[k] for k in keys)


def render(s: dict, choice: dict) -> str:
    lines = [f"REPRODUCE  {s['id']}  ({choice['title']})", f"  store: {s['store']}",
             f"  {choice['decision']}"]
    if s["names"]:
        c = s["counts"]
        pct = round(100.0 * c["rerun"] / c["original"], 1)
        lines += [f"  forked {incident.RUN} as {s['names'][0]}, replayed as {s['names'][1]}",
                  f"  re-executed {c['rerun']} of the {c['original']} original events ({pct}%), reused {c['reused']}, "
                  f"{c['removed']} no longer occur, {c['inserted']} inserted; the replay has {c['replay']} events"]
    lines.append(f"  final test run: {s['failures']} failing of {s['tests']}")
    for t in s["failing"]:
        lines.append(f"    still failing: {t}")
    for f in s.get("flips", []):
        lines.append(f"    {f['test']}: {f['before']} -> {f['after']}")
    lines.append(f"  recorded history intact (hash chain): {'yes' if s['intact'] else 'NO'}")
    m = s["matches_committed"]
    lines.append("  same result as the committed fixture: " + ("yes" if m else "NO" if m is False else "not checked (no committed store)"))
    return "\n".join(lines)
