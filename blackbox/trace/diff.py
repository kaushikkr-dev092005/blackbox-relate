"""Diff two runs: which events were added, removed or changed, which file versions diverged, which tests flipped.

Events are aligned on a stable key, `(ekey, input_hash)`... except that a changed event has a *different* input hash by
definition. So alignment is two-level: first by `ekey` (`<step>#<part>`, stable across a fork and its replay), then the
payload decides "same" or "changed". Inserted steps (for example a re-read added by a replay) have keys that exist on one
side only and show up as added.

The diff is computed by Cypher over the two runs in the store; the alignment is a join on `ekey`.
"""
from __future__ import annotations

ALIGN = """
MATCH (a:Event {run: $a})
OPTIONAL MATCH (b:Event {run: $b, ekey: a.ekey})
WITH a, b WHERE b IS NULL OR a.payload_hash <> b.payload_hash
RETURN a.ekey AS ekey, a.seq AS a_seq, b.seq AS b_seq, a.kind AS kind, a.agent AS agent,
       CASE WHEN b IS NULL THEN 'removed' ELSE 'changed' END AS change, a.status AS a_status, b.status AS b_status
ORDER BY coalesce(b.seq, a.seq)"""
ADDED = """
MATCH (b:Event {run: $b})
WHERE NOT EXISTS { MATCH (a:Event {run: $a, ekey: b.ekey}) }
RETURN b.ekey AS ekey, b.seq AS b_seq, b.kind AS kind, b.agent AS agent, b.status AS b_status ORDER BY b_seq"""
SAME_COUNT = """
MATCH (a:Event {run: $a}), (b:Event {run: $b, ekey: a.ekey}) WHERE a.payload_hash = b.payload_hash
RETURN count(a) AS n"""
VERSION_DIVERGENCE = """
MATCH (a:FileVersion {run: $a}) OPTIONAL MATCH (b:FileVersion {run: $b, path: a.path, version_no: a.version_no})
WITH a, b WHERE b IS NULL OR a.content_hash <> b.content_hash
RETURN a.path AS path, a.version_no AS version_no, CASE WHEN b IS NULL THEN 'missing in B' ELSE 'content differs' END AS change"""
FINAL_VERSION = """
MATCH (v:FileVersion {run: $run}) WITH v.path AS path, max(v.version_no) AS last
MATCH (f:FileVersion {run: $run, path: path, version_no: last}) RETURN path, f.content_hash AS hash"""
LAST_TEST_RUN = """
MATCH (e:Event {run: $run, kind: 'test_run'}) WITH e ORDER BY e.seq DESC LIMIT 1
MATCH (e)-[t:TRIGGERED]->(x:Test) RETURN x.nodeid AS test, t.result AS result"""
TEST_FLIPS = """
MATCH (ea:Event {run: $a, kind: 'test_run'}) WITH max(ea.seq) AS sa
MATCH (eb:Event {run: $b, kind: 'test_run'}) WITH sa, max(eb.seq) AS sb
MATCH (:Event {run: $a, seq: sa})-[ta:TRIGGERED]->(xa:Test)
MATCH (:Event {run: $b, seq: sb})-[tb:TRIGGERED]->(xb:Test {run: $b, nodeid: xa.nodeid})
WHERE ta.result <> tb.result
RETURN xa.nodeid AS test, ta.result AS before, tb.result AS after ORDER BY test"""


def run_stats(conn, run: str) -> dict:
    return conn.execute("MATCH (e:Event {run: $r}) WITH count(e) AS n MATCH (r:Run {id: $r}) "
                        "RETURN n AS events, r.kind AS kind, r.reexecuted AS reexecuted, r.reused AS reused, r.inserted AS inserted, "
                        "r.reexecuted_pct AS pct", {"r": run}).single().data()


def diff(conn, a: str, b: str) -> dict:
    rows = lambda q: [r.data() for r in conn.execute(q, {"a": a, "b": b, "run": a}).fetchall()]  # noqa: E731
    changed = rows(ALIGN)
    added = rows(ADDED)
    same = conn.execute(SAME_COUNT, {"a": a, "b": b}).single()["n"]
    return {
        "a": a, "b": b, "a_stats": run_stats(conn, a), "b_stats": run_stats(conn, b),
        "unchanged_events": same,
        "changed_events": [e for e in changed if e["change"] == "changed"],
        "removed_events": [e for e in changed if e["change"] == "removed"],
        "added_events": added,
        "divergent_versions": rows(VERSION_DIVERGENCE),
        "test_flips": rows(TEST_FLIPS),
        "final_versions_differ": _final_versions_differ(conn, a, b),
    }


def _final_versions_differ(conn, a: str, b: str) -> list[dict]:
    fa = {r["path"]: r["hash"] for r in (x.data() for x in conn.execute(FINAL_VERSION, {"run": a}).fetchall())}
    fb = {r["path"]: r["hash"] for r in (x.data() for x in conn.execute(FINAL_VERSION, {"run": b}).fetchall())}
    return [{"path": p, "a": fa.get(p, "")[:12], "b": fb.get(p, "")[:12]} for p in sorted(set(fa) | set(fb)) if fa.get(p) != fb.get(p)]


def render(d: dict) -> str:
    lines = [f"DIFF  {d['a']}  ->  {d['b']}", ""]
    b = d["b_stats"]
    total_b = b["events"]
    lines.append(f"Events: {d['unchanged_events']} unchanged, {len(d['changed_events'])} changed, {len(d['removed_events'])} removed, "
                 f"{len(d['added_events'])} added  (A has {d['a_stats']['events']}, B has {total_b})")
    if b.get("pct") is not None:
        lines.append(f"Replay cost: {b['reexecuted']} of the {b['reexecuted'] + b['reused']} recorded events re-executed ({b['pct']}%), "
                     f"{b['reused']} reused from the recording; plus {b['inserted']} new events the intervention added "
                     f"(so the replay has {b['events']})")
    lines += ["", "Test outcome flips (final test run):"]
    lines += [f"  {f['test']}: {f['before']} -> {f['after']}" for f in d["test_flips"]] or ["  none"]
    lines += ["", "Final file versions that differ:"]
    lines += [f"  {v['path']}  ({v['a']} -> {v['b']})" for v in d["final_versions_differ"]] or ["  none"]
    lines += ["", f"Divergent file versions: {len(d['divergent_versions'])}"]
    lines += [f"  {v['path']}@v{v['version_no']}: {v['change']}" for v in d["divergent_versions"][:12]]
    first = (d["changed_events"] + d["added_events"])[:6]
    if first:
        lines += ["", "First diverging events:"]
        lines += [f"  {e['ekey']}  [{e.get('kind')}] {e.get('agent')}" + (f"  {e.get('a_status')} -> {e.get('b_status')}" if 'a_status' in e else "") for e in first]
    return "\n".join(lines)
