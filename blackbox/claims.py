"""Pre-edit coordination: session-scoped file claims, a decision before an edit, and durable decision events.

Two sessions that are about to edit related files should find out BEFORE they edit, and be told who, where, why, which tests are
at risk and what to do next. This module has three parts.

1. A **claim book** (graph nodes, one transaction per operation). A claim is exclusive, scoped to a session, leased, and carries a
   random token. `ActiveClaim {id: <path>}` is unique, so two exclusive grants of one path cannot both commit even if two writers
   reach the database at once (a constraint, not only a lock). Releases and renewals must present the token of the claim they
   mean: a delayed release with an old token can never clear a newer claim. Leases expire; an expired claim is reaped by the next
   operation, so a crashed or disconnected session recovers without anyone calling it.
2. A **coupling graph** joining the static structure (imports and CALLS between files) with historical co-change learned from Git.
   Static edges are facts about the code at this revision; co-change edges are probabilities learned from history. They are never mixed.
3. A **policy** (`claims-policy/1`, below) that turns "who holds what" plus "how are these files related" into one of four
   decisions. The decision and its explanation are one result: `explain` renders the same fields the machine reads.

Policy `claims-policy/1`, evaluated for session S about to edit path P (claims of S itself never conflict with S):

    hold          another session holds an active exclusive claim on P itself (a direct conflict).
    advise        another session holds an active claim on a file within two hops of P. Each hop is a static edge (an import or a
                  call between files) or a co-change edge that passed the threshold (support >= 2 commits and confidence >= 0.5, learned
                  from commits before the evaluation cut-off). `coupling` says `static` when every hop is static and `probabilistic`
                  as soon as one hop is historical only.
    insufficient  nothing conflicts that can be seen, but the check cannot be trusted: P (or a claimed file) is not in the index
                  (another language, a new file, no graph), and other sessions hold claims. Absence of a conflict is not shown.
    allow         no other session holds a claim within two hops of P, and every claimed file is in the index.

Enforcement boundary: `propose_edit` through the gateway refuses a `hold` and leaves the working tree untouched. A client that
writes files directly (an editor, `git`, a shell) never calls the gateway, so nothing here can stop it. It can only be told, if it asks.
"""
from __future__ import annotations

import ast
import json
import secrets
import subprocess
from collections import defaultdict, deque
from dataclasses import dataclass, field
from pathlib import Path

POLICY = "claims-policy/1"
DEFAULT_LEASE = 300.0
MAX_HOPS = 2
COCHANGE_MIN_SUPPORT = 2
COCHANGE_MIN_CONFIDENCE = 0.5
COCHANGE_MAX_FILES_PER_COMMIT = 30     # a bulk reformat touches everything and says nothing about coupling

ENFORCEMENT = {
    "enforced": ["gateway propose_edit (refuses a hold; the working tree stays byte-identical)"],
    "advisory": ["claim_files / check_edit / claims_status: any client can ask, and a hold is only a recommendation to it"],
    "not_enforceable": ["direct filesystem writes, editors, shell commands and git operations that never call the gateway"],
}


# ---------------------------------------------------------------------------------------------------- schema
def ensure_schema(conn) -> None:
    for label in ("Claim", "ActiveClaim", "ClaimRequest"):
        conn.execute(f"CREATE CONSTRAINT {label.lower()}_id IF NOT EXISTS FOR (n:{label}) REQUIRE n.id IS UNIQUE")


def _iso(t: float) -> str:
    import datetime as dt
    return dt.datetime.fromtimestamp(t, dt.timezone.utc).isoformat(timespec="milliseconds")


# ---------------------------------------------------------------------------------------------------- the claim book
def reap(conn, now: float, seq: int) -> list[dict]:
    """End every active claim whose lease has run out. Returns what was reaped. Call inside the caller's transaction."""
    rows = [r.data() for r in conn.execute(
        "MATCH (c:Claim {state: 'active'}) WHERE c.expires_epoch <= $now RETURN c.id AS id, c.path AS path, c.session AS session, c.expires_at AS expires_at",
        {"now": now}).fetchall()]
    for r in rows:
        conn.execute("MATCH (c:Claim {id: $id}) SET c.state = 'expired', c.ended_seq = $seq, c.ended_reason = 'lease expired'", {"id": r["id"], "seq": seq})
        conn.execute("MATCH (a:ActiveClaim {id: $p}) WHERE a.claim_id = $id DELETE a", {"p": r["path"], "id": r["id"]})
    return rows


def active_claims(conn) -> list[dict]:
    return [r.data() for r in conn.execute(
        "MATCH (c:Claim {state: 'active'}) RETURN c.id AS claim_id, c.path AS path, c.session AS session, c.expires_at AS expires_at, "
        "c.granted_seq AS granted_seq ORDER BY c.path").fetchall()]


def _claim_by_path(conn, path: str) -> dict | None:
    row = conn.execute("MATCH (a:ActiveClaim {id: $p}) MATCH (c:Claim {id: a.claim_id}) RETURN c.id AS claim_id, c.session AS session, "
                       "c.token AS token, c.expires_epoch AS expires_epoch, c.expires_at AS expires_at, c.ttl AS ttl", {"p": path}).fetchone()
    return row.data() if row else None


def grant(conn, session: str, paths: list[str], request_id: str, ttl: float, seq: int, now: float, fail_after: int | None = None) -> dict:
    """Claim `paths` exclusively for `session`, all or nothing. Idempotent per `request_id` (a retry returns the stored answer).

    `fail_after` raises after that many paths have been written: a hook for proving that a failed transaction leaves no claim behind."""
    prior = conn.execute("MATCH (r:ClaimRequest {id: $id}) RETURN r.result AS result, r.session AS session", {"id": request_id}).fetchone()
    if prior is not None:
        if prior["session"] != session:
            return {"granted": False, "retry": False, "error": f"request id {request_id!r} belongs to another session"}
        return {**json.loads(prior["result"]), "retry": True}
    expired = reap(conn, now, seq)
    holders = []
    for p in paths:
        held = _claim_by_path(conn, p)
        if held and held["session"] != session:
            holders.append({"path": p, "session": held["session"], "claim_id": held["claim_id"], "expires_at": held["expires_at"]})
    if holders:
        result = {"granted": False, "request_id": request_id, "policy": POLICY, "decision": "hold", "held_by": holders, "claims": [],
                  "expired_before": [e["id"] for e in expired]}
    else:
        claims = []
        for i, p in enumerate(paths):
            held = _claim_by_path(conn, p)
            if held:                                             # the session already holds it: extend the lease, keep the token
                conn.execute("MATCH (c:Claim {id: $id}) SET c.expires_epoch = $e, c.expires_at = $at, c.renewed_seq = $seq",
                             {"id": held["claim_id"], "e": now + ttl, "at": _iso(now + ttl), "seq": seq})
                claims.append({"path": p, "claim_id": held["claim_id"], "token": held["token"], "expires_at": _iso(now + ttl), "renewed": True})
            else:
                cid, token = f"claim-{seq:04d}-{i + 1}", secrets.token_hex(8)
                conn.execute("CREATE (:Claim {id: $id, path: $p, session: $s, token: $t, mode: 'exclusive', state: 'active', granted_seq: $seq, "
                             "granted_at: $at, ttl: $ttl, expires_epoch: $e, expires_at: $ea, request_id: $r})",
                             {"id": cid, "p": p, "s": session, "t": token, "seq": seq, "at": _iso(now), "ttl": ttl, "e": now + ttl,
                              "ea": _iso(now + ttl), "r": request_id})
                conn.execute("CREATE (:ActiveClaim {id: $p, claim_id: $id})", {"p": p, "id": cid})      # unique per path: the constraint
                claims.append({"path": p, "claim_id": cid, "token": token, "expires_at": _iso(now + ttl), "renewed": False})
            if fail_after is not None and i + 1 >= fail_after:
                raise RuntimeError("injected failure after writing claim %d" % (i + 1))
        result = {"granted": True, "request_id": request_id, "policy": POLICY, "decision": "allow", "claims": claims, "held_by": [],
                  "expired_before": [e["id"] for e in expired]}
    conn.execute("CREATE (:ClaimRequest {id: $id, session: $s, seq: $seq, result: $r})", {"id": request_id, "s": session, "seq": seq, "r": json.dumps(result)})
    return result


def release(conn, session: str, path: str, token: str, seq: int, now: float, reason: str = "released") -> dict:
    """End a claim. The token must be the one issued for the claim that is CURRENTLY active on `path`."""
    reap(conn, now, seq)
    held = _claim_by_path(conn, path)
    if held is None:
        return {"released": False, "path": path, "reason": "no active claim on this path (it expired, or was already released)"}
    if held["session"] != session or not secrets.compare_digest(str(held["token"]), str(token)):
        return {"released": False, "path": path, "reason": "stale or foreign token: the claim on this path is a different, newer claim; nothing was cleared"}
    conn.execute("MATCH (c:Claim {id: $id}) SET c.state = 'released', c.ended_seq = $seq, c.ended_reason = $why", {"id": held["claim_id"], "seq": seq, "why": reason})
    conn.execute("MATCH (a:ActiveClaim {id: $p}) DELETE a", {"p": path})
    return {"released": True, "path": path, "claim_id": held["claim_id"], "reason": reason}


def renew(conn, session: str, path: str, token: str, ttl: float, seq: int, now: float) -> dict:
    reap(conn, now, seq)
    held = _claim_by_path(conn, path)
    if held is None:
        return {"renewed": False, "path": path, "reason": "no active claim on this path: the lease expired or it was released; claim it again"}
    if held["session"] != session or not secrets.compare_digest(str(held["token"]), str(token)):
        return {"renewed": False, "path": path, "reason": "stale or foreign token"}
    conn.execute("MATCH (c:Claim {id: $id}) SET c.expires_epoch = $e, c.expires_at = $at, c.renewed_seq = $seq",
                 {"id": held["claim_id"], "e": now + ttl, "at": _iso(now + ttl), "seq": seq})
    return {"renewed": True, "path": path, "claim_id": held["claim_id"], "expires_at": _iso(now + ttl)}


def claims_at(conn, seq: int) -> list[dict]:
    """The claims that were active after step `seq`, from the durable record (granted at or before it, not ended at or before it)."""
    return [r.data() for r in conn.execute(
        "MATCH (c:Claim) WHERE c.granted_seq <= $s AND (c.ended_seq IS NULL OR c.ended_seq > $s) "
        "RETURN c.id AS claim_id, c.path AS path, c.session AS session, c.granted_seq AS granted_seq, c.ended_seq AS ended_seq, c.state AS state "
        "ORDER BY c.path", {"s": seq}).fetchall()]


# ---------------------------------------------------------------------------------------------------- coupling graph
@dataclass
class Coupling:
    """Files, the static edges between them, the historical co-change between them, and which tests cover each file."""
    files: set[str] = field(default_factory=set)
    static: dict[frozenset, list[dict]] = field(default_factory=dict)
    cochange: dict[frozenset, dict] = field(default_factory=dict)
    tests: dict[str, list[str]] = field(default_factory=dict)
    gaps: list[str] = field(default_factory=list)

    def edges_from(self, f: str) -> list[tuple[str, dict]]:
        out = []
        for key, ev in self.static.items():
            if f in key:
                other = next(iter(key - {f})) if len(key) == 2 else f
                out.append((other, {"kind": "static", "evidence": ev}))
        for key, c in self.cochange.items():
            if f in key and c["support"] >= COCHANGE_MIN_SUPPORT and c["confidence"] >= COCHANGE_MIN_CONFIDENCE:
                other = next(iter(key - {f})) if len(key) == 2 else f
                out.append((other, {"kind": "cochange", "evidence": c}))
        return out


def static_edges(target: Path, files: set[str], calls: list[dict]) -> dict[frozenset, list[dict]]:
    """Import edges (parsed from the source) and CALLS edges (from the graph), between project files. Undirected for coordination."""
    modmap = {}
    for f in files:
        parts = list(Path(f).with_suffix("").parts)
        if parts and parts[-1] == "__init__":
            parts = parts[:-1]
        modmap[".".join(parts)] = f
    edges: dict[frozenset, list[dict]] = defaultdict(list)
    for f in sorted(files):
        p = target / f
        if p.suffix != ".py" or not p.exists():
            continue
        try:
            tree = ast.parse(p.read_text(encoding="utf-8"))
        except SyntaxError:
            continue
        pkg = ".".join(Path(f).parent.parts)
        for node in ast.walk(tree):
            cands: list[str] = []
            if isinstance(node, ast.Import):
                cands = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                base = node.module or ""
                if node.level:
                    up = pkg.split(".") if pkg else []
                    up = up[: len(up) - (node.level - 1)] if node.level > 1 else up
                    base = ".".join([*up, base]).strip(".")
                cands = [base] + [f"{base}.{a.name}" for a in node.names]
            for m in cands:
                g = modmap.get(m)
                if g and g != f:
                    edges[frozenset((f, g))].append({"kind": "import", "from": f, "to": g, "detail": f"{f} imports {m} (line {node.lineno})"})
    for c in calls:
        if c["a"] != c["b"]:
            edges[frozenset((c["a"], c["b"]))].append({"kind": "call", "from": c["a"], "to": c["b"], "count": c["n"],
                                                       "detail": f"{c['a']} calls {c['b']} ({c['n']} call site(s); e.g. {c['example']})"})
    return dict(edges)


def build_coupling(conn, target: Path, cochange: dict[frozenset, dict] | None = None, git_gap: str | None = None) -> Coupling:
    files = {r["id"] for r in (x.data() for x in conn.execute("MATCH (f:File) RETURN f.id AS id").fetchall())}
    calls = [r.data() for r in conn.execute(
        "MATCH (a:File)-[:CONTAINS]->(s:Symbol)-[c:CALLS]->(t:Symbol)<-[:CONTAINS]-(b:File) WHERE a.id <> b.id "
        "RETURN a.id AS a, b.id AS b, count(*) AS n, min(s.qname + ' -> ' + t.qname) AS example").fetchall()]
    tests: dict[str, set[str]] = defaultdict(set)
    for r in conn.execute("MATCH (t:TestCase)-[:COVERS]->(s:Symbol)<-[:CONTAINS]-(f:File) RETURN f.id AS f, collect(DISTINCT t.id) AS tests").fetchall():
        d = r.data()
        tests[d["f"]].update(d["tests"])
    cp = Coupling(files=files, static=static_edges(target, files, calls), cochange=cochange or {}, tests={k: sorted(v) for k, v in tests.items()})
    if not cp.tests:
        cp.gaps.append("no test coverage is recorded in the store, so likely affected tests cannot be listed")
    if cochange is None:
        cp.gaps.append(git_gap or "no Git history was supplied: historical co-change is unavailable")
    return cp


def cochange_from_git(repo: Path, subdir: str = "", until: str | None = None, max_commits: int = 2000) -> dict[frozenset, dict]:
    """Pairs of files that changed in the same commit, learned only from commits up to `until` (a revision; default HEAD).

    confidence(a, b) = commits touching both / commits touching the less-changed of the two. Bulk commits are ignored."""
    cmd = ["git", "-C", str(repo), "log", "--name-only", "--no-merges", "--pretty=format:@@%H", f"--max-count={max_commits}"]
    cmd.append(until or "HEAD")
    if subdir:
        cmd += ["--", subdir]
    out = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
    if out.returncode != 0:
        raise RuntimeError(f"git log failed: {out.stderr.strip()}")
    commits: list[tuple[str, list[str]]] = []
    for block in out.stdout.split("@@")[1:]:
        lines = [x for x in block.splitlines() if x.strip()]
        sha, names = lines[0], lines[1:]
        if subdir:
            names = [n[len(subdir) + 1:] for n in names if n.startswith(subdir.rstrip("/") + "/")]
        if 1 < len(names) <= COCHANGE_MAX_FILES_PER_COMMIT:
            commits.append((sha, sorted(set(names))))
    per_file: dict[str, int] = defaultdict(int)
    pair: dict[frozenset, list[str]] = defaultdict(list)
    for sha, names in commits:
        for n in names:
            per_file[n] += 1
        for i, a in enumerate(names):
            for b in names[i + 1:]:
                pair[frozenset((a, b))].append(sha)
    result = {}
    for key, shas in pair.items():
        a, b = sorted(key)
        result[key] = {"support": len(shas), "confidence": round(len(shas) / min(per_file[a], per_file[b]), 3), "commits": [s[:10] for s in shas[:5]]}
    return result


# ---------------------------------------------------------------------------------------------------- the decision
def _search(cp: Coupling, start: str, goal: str) -> list[dict] | None:
    """Fewest hops (at most MAX_HOPS), then fewest historical-only hops. Returns the path as a list of hop dicts."""
    best: list[dict] | None = None
    frontier = deque([(start, [])])
    while frontier:
        node, path = frontier.popleft()
        if node == goal and path:
            if best is None or (len(path), sum(h["kind"] == "cochange" for h in path)) < (len(best), sum(h["kind"] == "cochange" for h in best)):
                best = path
            continue
        if len(path) >= MAX_HOPS:
            continue
        for other, edge in cp.edges_from(node):
            if other in {h["from"] for h in path} or other == start:
                continue
            ev = edge["evidence"]
            text = (ev[0]["detail"] + (f" (+{len(ev) - 1} more)" if len(ev) > 1 else "")) if edge["kind"] == "static" else \
                (f"{node} and {other} changed together in {ev['support']} commits before the cut-off (confidence {ev['confidence']})")
            frontier.append((other, path + [{"from": node, "to": other, "kind": edge["kind"], "evidence": text}]))
    return best


def decide(session: str, path: str, claims: list[dict], cp: Coupling | None) -> dict:
    """The decision for `session` about to edit `path`, with everything needed to explain and re-walk it."""
    others = [c for c in claims if c["session"] != session]
    mine = [c for c in claims if c["session"] == session and c["path"] == path]
    result = {"policy": POLICY, "session": session, "path": path, "decision": "allow", "direct": False, "coupling": None, "conflicts": [],
              "tests": [], "indexed": bool(cp and path in cp.files), "gaps": list(cp.gaps) if cp else ["no file graph is available"], "owned": bool(mine)}
    direct = [c for c in others if c["path"] == path]
    if direct:
        result.update(decision="hold", direct=True, conflicts=[{"session": c["session"], "path": c["path"], "claim_id": c["claim_id"], "expires_at": c["expires_at"],
                                                                "hops": 0, "kind": "direct", "edges": []} for c in direct])
    elif not others:
        pass
    elif cp is None or path not in cp.files:
        result.update(decision="insufficient", gaps=result["gaps"] + [f"{path} is not in the file index, so its relationships to claimed files are unknown"])
    else:
        unknown = [c for c in others if c["path"] not in cp.files]
        for c in others:
            if c["path"] in cp.files:
                hops = _search(cp, path, c["path"])
                if hops:
                    kind = "static" if all(h["kind"] == "static" for h in hops) else "probabilistic"
                    result["conflicts"].append({"session": c["session"], "path": c["path"], "claim_id": c["claim_id"], "expires_at": c["expires_at"],
                                                "hops": len(hops), "kind": kind, "edges": hops})
        if result["conflicts"]:
            result["conflicts"].sort(key=lambda c: (c["kind"] != "static", c["hops"], c["path"]))
            result.update(decision="advise", coupling="static" if any(c["kind"] == "static" for c in result["conflicts"]) else "probabilistic")
        elif unknown:
            result.update(decision="insufficient", gaps=result["gaps"] + [f"{c['session']} holds {c['path']}, which is not in the file index" for c in unknown])
    if cp:
        seen = []
        for f in [path] + [c["path"] for c in result["conflicts"]]:
            for t in cp.tests.get(f, []):
                if t not in seen:
                    seen.append(t)
        result["tests"] = seen[:8]
    result["next_action"] = next_action(result)
    result["explanation"] = explain(result)
    return result


def next_action(r: dict) -> str:
    d = r["decision"]
    if d == "hold":
        c = r["conflicts"][0]
        return (f"Do not edit {r['path']}. {c['session']} holds it until {c['expires_at']}. Edit something else, or ask {c['session']} to release it "
                f"(handoff) and claim it then.")
    if d == "advise":
        c = r["conflicts"][0]
        tests = f" Run {', '.join(r['tests'][:3])} afterwards." if r["tests"] else ""
        return f"Claim {r['path']} and tell {c['session']} what you change; their claim on {c['path']} is {c['hops']} hop(s) away.{tests}"
    if d == "insufficient":
        return f"Treat {r['path']} as possibly conflicting: the check could not see the relationship. Ask the other sessions what they hold, then claim it."
    return f"Claim {r['path']} and edit." if not r["owned"] else f"You already hold {r['path']}; edit, then release it at handoff or after verification."


def explain(r: dict) -> str:
    """The explanation is generated from the decision's own fields, so the two cannot disagree."""
    head = f"{r['decision'].upper()} ({r['policy']}): {r['session']} editing {r['path']}."
    lines = [head]
    for c in r["conflicts"]:
        if c["kind"] == "direct":
            lines.append(f"  direct conflict: {c['session']} holds an active exclusive claim on {c['path']} until {c['expires_at']}.")
            continue
        lines.append(f"  {c['kind']} coupling: {c['session']} holds {c['path']} ({c['hops']} hop(s) from {r['path']}).")
        lines += [f"    hop {i}: {h['from']} -> {h['to']} [{h['kind']}] {h['evidence']}" for i, h in enumerate(c["edges"], 1)]
    if r["decision"] == "insufficient":
        lines += [f"  cannot rule out a conflict: {g}" for g in r["gaps"]]
    elif r["decision"] == "allow" and r["gaps"]:
        lines += [f"  note: {g}" for g in r["gaps"]]
    if r["tests"]:
        lines.append("  likely affected tests: " + ", ".join(r["tests"]))
    lines.append("  next: " + r["next_action"])
    return "\n".join(lines)


def rewalk(result: dict, cp: Coupling) -> bool:
    """Re-walk the stored explanation paths against the graph: every hop must still be an edge there. Used by the tests and by reviewers."""
    for c in result["conflicts"]:
        for h in c["edges"]:
            if not any(o == h["to"] and e["kind"] == ("static" if h["kind"] == "static" else "cochange") for o, e in cp.edges_from(h["from"])):
                return False
    return True
