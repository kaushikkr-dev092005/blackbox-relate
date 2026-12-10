"""The gateway's pre-edit coordination tools (claims.py is the logic; this is the single-writer plumbing around it).

Every tool call is one transaction behind the gateway's write lock and writes one `Step` (action `claim`, `check_edit`, `release_claim`,
`renew_claim`), so the decisions are durable events on the same global `seq` as every other step and show up in the existing timeline.
A decision's structured payload is also kept on a `ClaimDecision` node, so the explanation can be re-walked later.
"""
from __future__ import annotations

import json
import re
import subprocess
import time
import uuid
from pathlib import Path

from blackbox import claims

PATH_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_./-]{0,200}$")


class ClaimsMixin:
    clock = staticmethod(time.time)         # tests replace this to move time without sleeping
    _cochange = None
    _cochange_gap: str | None = None
    _coupling = None

    # ------------------------------------------------------------------------------------------ inputs
    def _tool_error(self, message: str):
        from blackbox.gateway import ToolError
        return ToolError(message)

    def _check_paths(self, paths) -> list[str]:
        if not isinstance(paths, list) or not paths or len(paths) > 50:
            raise self._tool_error("paths must be a list of 1 to 50 repository-relative file paths")
        out = []
        for p in paths:
            if not isinstance(p, str) or not PATH_RE.match(p) or ".." in Path(p).parts or p.startswith("/"):
                raise self._tool_error(f"invalid path {p!r}: use a repository-relative path with forward slashes")
            out.append(p)
        return sorted(set(out))

    def set_cochange(self, cochange: dict | None, gap: str | None = None) -> None:
        """Supply historical co-change (from `claims.cochange_from_git`) learned with a cut-off the caller controls."""
        self._cochange, self._cochange_gap, self._coupling = cochange, gap, None

    def coupling(self):
        if self._coupling is None:
            if self._cochange is None and self._cochange_gap is None:
                try:
                    top = subprocess.run(["git", "-C", str(self.target), "rev-parse", "--show-toplevel"], capture_output=True, text=True, encoding="utf-8")
                    if top.returncode != 0:
                        raise RuntimeError("the target is not in a Git repository")
                    root = Path(top.stdout.strip()).resolve()
                    prefix = self.target.relative_to(root).as_posix()
                    self._cochange = claims.cochange_from_git(root, "" if prefix == "." else prefix)
                except (RuntimeError, ValueError, OSError) as exc:
                    self._cochange, self._cochange_gap = None, f"historical co-change is unavailable: {exc}"
            self._coupling = self._db(lambda c: claims.build_coupling(c, self.target, self._cochange, self._cochange_gap))
        return self._coupling

    # ------------------------------------------------------------------------------------------ tools
    def check_edit(self, session: str, path: str) -> dict:
        """Ask before editing `path`: allow, advise, hold or insufficient evidence, with the conflicting session, the path of up to two hops
        with the evidence for each, the likely affected tests and the next action. Records a durable decision event; changes no file."""
        self._check_agent(session)
        (path,) = self._check_paths([path])
        cp = self.coupling()
        with self._write_lock:
            seq, now = self.seq + 1, self.clock()

            def work(conn):
                claims.reap(conn, now, seq)
                result = claims.decide(session, path, claims.active_claims(conn), cp)
                sid = self._step(conn, seq, session, "check_edit", result["decision"], f"check {path}: {result['decision']}", result["explanation"])
                conn.execute("MATCH (st:Step {id: $sid}) CREATE (st)-[:DECIDED {seq: $seq}]->(:ClaimDecision {id: $id, seq: $seq, session: $s, path: $p, "
                             "decision: $d, policy: $pol, payload: $payload})",
                             {"sid": sid, "seq": seq, "id": f"decision-{seq:04d}", "s": session, "p": path, "d": result["decision"], "pol": claims.POLICY,
                              "payload": json.dumps(result, sort_keys=True)})
                return sid, result
            sid, result = self._txn(work)
            self.seq = seq
            return self._result(seq, sid, **result)

    def claim_files(self, session: str, paths: list[str], request_id: str | None = None, ttl_seconds: float = claims.DEFAULT_LEASE,
                    _fail_after: int | None = None) -> dict:
        """Claim files exclusively for a session. All or nothing, atomic, idempotent per request_id. Tokens in the answer are needed to release or renew."""
        self._check_agent(session)
        paths = self._check_paths(paths)
        ttl = float(ttl_seconds)
        if not 1.0 <= ttl <= 86400.0:
            raise self._tool_error("ttl_seconds must be between 1 and 86400")
        request_id = request_id or f"req-{uuid.uuid4().hex[:12]}"
        if not re.match(r"^[A-Za-z0-9_.:-]{1,80}$", request_id):
            raise self._tool_error("request_id must be 1 to 80 characters of letters, digits and _.:-")
        with self._write_lock:
            seq, now = self.seq + 1, self.clock()

            def work(conn):
                r = claims.grant(conn, session, paths, request_id, ttl, seq, now, fail_after=_fail_after)
                if r.get("retry") or r.get("error"):          # a retry (or a refused request id) is answered from the stored record: no new step
                    return None, r
                sid = self._step(conn, seq, session, "claim", "granted" if r["granted"] else "held",
                                 f"claim {', '.join(paths)}: {'granted' if r['granted'] else 'held by ' + ', '.join(sorted({h['session'] for h in r['held_by']}))}",
                                 json.dumps({k: v for k, v in r.items() if k != "claims"}, sort_keys=True))
                for c in r["claims"]:
                    conn.execute("MATCH (st:Step {id: $sid}), (c:Claim {id: $c}) CREATE (st)-[:CLAIMED {seq: $seq}]->(c)", {"sid": sid, "c": c["claim_id"], "seq": seq})
                return sid, r
            sid, r = self._txn(work)          # an exception here rolls everything back: no claim, no step, `seq` not consumed
            if sid is None:
                return {"head_seq": self.seq, **r}
            self.seq = seq
            return self._result(seq, sid, **r)

    def release_claim(self, session: str, path: str, token: str, reason: str = "released") -> dict:
        """End a claim ('released', 'verified' or 'handoff'). The token must belong to the claim that is active now; a stale one clears nothing."""
        self._check_agent(session)
        (path,) = self._check_paths([path])
        with self._write_lock:
            seq, now = self.seq + 1, self.clock()

            def work(conn):
                r = claims.release(conn, session, path, str(token), seq, now, reason)
                sid = self._step(conn, seq, session, "release_claim", "released" if r["released"] else "refused",
                                 f"release {path}: {'ok' if r['released'] else r['reason']}", json.dumps(r, sort_keys=True))
                return sid, r
            sid, r = self._txn(work)
            self.seq = seq
            return self._result(seq, sid, **r)

    def renew_claim(self, session: str, path: str, token: str, ttl_seconds: float = claims.DEFAULT_LEASE) -> dict:
        self._check_agent(session)
        (path,) = self._check_paths([path])
        with self._write_lock:
            seq, now = self.seq + 1, self.clock()

            def work(conn):
                r = claims.renew(conn, session, path, str(token), float(ttl_seconds), seq, now)
                sid = self._step(conn, seq, session, "renew_claim", "ok" if r["renewed"] else "refused",
                                 f"renew {path}: {'ok' if r['renewed'] else r['reason']}", json.dumps(r, sort_keys=True))
                return sid, r
            sid, r = self._txn(work)
            self.seq = seq
            return self._result(seq, sid, **r)

    def end_session(self, session: str, reason: str = "handoff") -> dict:
        """A session is done (or has been declared dead): release everything it holds. For an operator or the session itself, not for peers."""
        self._check_agent(session)
        with self._write_lock:
            seq, now = self.seq + 1, self.clock()

            def work(conn):
                claims.reap(conn, now, seq)
                mine = [c for c in claims.active_claims(conn) if c["session"] == session]
                for c in mine:
                    conn.execute("MATCH (c:Claim {id: $id}) SET c.state = 'released', c.ended_seq = $seq, c.ended_reason = $why", {"id": c["claim_id"], "seq": seq, "why": reason})
                    conn.execute("MATCH (a:ActiveClaim {id: $p}) DELETE a", {"p": c["path"]})
                sid = self._step(conn, seq, session, "release_claim", "released", f"end session {session}: released {len(mine)} claim(s) ({reason})",
                                 json.dumps([c["path"] for c in mine]))
                return sid, mine
            sid, mine = self._txn(work)
            self.seq = seq
            return self._result(seq, sid, released=[c["path"] for c in mine], reason=reason)

    def claims_status(self, at_seq: int | None = None) -> dict:
        """Active claims now, or as they were after step `at_seq` (rewind). Also states what this gateway can and cannot enforce."""
        def job(conn):
            if at_seq is None:
                now = self.clock()
                rows = [dict(r, lease_over=False) for r in claims.active_claims(conn)]
                epoch = {r["id"]: r["e"] for r in (x.data() for x in conn.execute("MATCH (c:Claim {state: 'active'}) RETURN c.id AS id, c.expires_epoch AS e").fetchall())}
                for r in rows:
                    r["lease_over"] = epoch.get(r["claim_id"], now + 1) <= now        # expired but not yet reaped: it recovers on the next operation
                return rows
            return claims.claims_at(conn, int(at_seq))
        return {"at_seq": at_seq, "head_seq": self.seq, "policy": claims.POLICY, "claims": self._db(job), "enforcement": claims.ENFORCEMENT}

    def _claim_holder(self, conn, file: str, agent: str) -> dict | None:
        """The other session whose live claim covers `file`, for the propose_edit enforcement point."""
        row = conn.execute("MATCH (a:ActiveClaim {id: $p}) MATCH (c:Claim {id: a.claim_id}) WHERE c.session <> $s AND c.expires_epoch > $now "
                           "RETURN c.session AS session, c.expires_at AS expires_at, c.id AS claim_id", {"p": file, "s": agent, "now": self.clock()}).fetchone()
        return row.data() if row else None
