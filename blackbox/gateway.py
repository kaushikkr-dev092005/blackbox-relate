"""The Blackbox gateway: the one process that writes the Relate store.

Relate allows one writer process per store, so agents never open the store. They call the gateway's
tools (over MCP); the gateway serialises every write behind a lock, assigns a global monotonic
`seq`, and commits each tool call as one explicit transaction. Reads go through the same
dedicated database thread, so a read never observes a half-written step.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import shutil
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable

from blackbox import claims, edits, queries
from blackbox.gateway_capture import CaptureMixin
from blackbox.gateway_claims import ClaimsMixin
from blackbox.embedding import embed
from blackbox.schema import EMBED_DIM, SCHEMA_DOC, ensure_schema, ensure_vector_indexes
from blackbox.store import open_store
from blackbox.targetrun import parse_failures, run_pytest

AGENT_RE = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
SELECTOR_RE = re.compile(r"^tests/[\w./-]+(::[\w\[\]\-. ]+)?$")
MAX_ROWS = 100
BLAST_HOPS = 3
DRY_RUN_TIMEOUT = 60.0

_WRITE_WORDS = re.compile(
    r"\b(CREATE|MERGE|DELETE|DETACH|SET|REMOVE|DROP|FOREACH|LOAD|IMPORT|GRANT|DENY|REVOKE|ALTER|RENAME|START|STOP)\b",
    re.IGNORECASE)
_STRINGS = re.compile(r"'(?:\\.|[^'\\])*'|\"(?:\\.|[^\"\\])*\"|`[^`]*`")
_COMMENTS = re.compile(r"//[^\n]*|/\*.*?\*/", re.DOTALL)

STEP_CYPHER = (
    "MERGE (a:Agent {id: $agent}) ON CREATE SET a.role = $agent, a.seq = $seq "
    "WITH a MATCH (r:Run {id: $run}) "
    "CREATE (a)-[:EXECUTED {seq: $seq}]->(s:Step {id: $sid, seq: $seq, ts: $ts, action: $action, "
    "outcome: $outcome, summary: $summary, detail: $detail, embedding: vector($emb, " + str(EMBED_DIM) + ", FLOAT32)})"
    "-[:IN_RUN]->(r)"
)


class ToolError(Exception):
    """A request the gateway refuses (bad input). Not recorded as a step."""


def is_read_only(statement: str) -> bool:
    stripped = _COMMENTS.sub(" ", _STRINGS.sub("''", statement))
    return _WRITE_WORDS.search(stripped) is None


def jsonable(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, dict):
        return {k: jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [jsonable(v) for v in value]
    if hasattr(value, "coordinate_type") and hasattr(value, "values"):
        return f"<vector dim={len(value.values)}>"
    return str(value)


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="milliseconds")


class Gateway(ClaimsMixin, CaptureMixin):
    def __init__(self, store_path: str | Path, target_dir: str | Path, run_id: str = "run-1"):
        self.store_path = str(store_path)
        self.target = Path(target_dir).resolve()
        self.run_id = run_id
        self._write_lock = threading.RLock()
        self._db_thread = ThreadPoolExecutor(max_workers=1, thread_name_prefix="relate-db")
        self._conn = self._db_thread.submit(open_store, self.store_path).result()  # raises StoreLocked
        self._closed = False
        self.seq = 0
        self._db(self._init_store)

    # ----- database thread plumbing -------------------------------------------------------
    def _db(self, fn: Callable[[Any], Any]) -> Any:
        return self._db_thread.submit(lambda: fn(self._conn)).result()

    def _txn(self, fn: Callable[[Any], Any]) -> Any:
        def job(conn):
            conn.autocommit = False
            try:
                out = fn(conn)
                conn.commit()
                return out
            except BaseException:
                conn.rollback()
                raise
            finally:
                conn.autocommit = True
        return self._db(job)

    def _init_store(self, conn) -> None:
        ensure_schema(conn)
        ensure_vector_indexes(conn)
        claims.ensure_schema(conn)
        if not conn.execute("MATCH (m:Meta {id: 'seed'}) RETURN count(m) AS c").single()["c"]:
            raise ToolError("store has no seed graph; run `python -m blackbox seed` first")
        if not conn.execute("MATCH (r:Run {id: $r}) RETURN count(r) AS c", {"r": self.run_id}).single()["c"]:
            conn.execute("CREATE (:Run {id: $r, started_at: $t, seq: 0})", {"r": self.run_id, "t": _now()})
        self.seq = conn.execute("MATCH (s:Step) RETURN coalesce(max(s.seq), 0) AS m").single()["m"]

    def close(self) -> None:
        with self._write_lock:
            if not self._closed:
                self._closed = True
                self._db_thread.submit(self._conn.close).result()
                self._db_thread.shutdown(wait=True)

    # ----- helpers --------------------------------------------------------------------------
    def _check_agent(self, agent: str) -> str:
        if not isinstance(agent, str) or not AGENT_RE.match(agent):
            raise ToolError("agent must match ^[a-z][a-z0-9_-]{0,31}$")
        return agent

    def _step(self, conn, seq: int, agent: str, action: str, outcome: str, summary: str, detail: str = "") -> str:
        sid = f"step-{seq:04d}"
        conn.execute(STEP_CYPHER, {
            "agent": agent, "seq": seq, "run": self.run_id, "sid": sid, "ts": _now(), "action": action,
            "outcome": outcome, "summary": summary, "detail": detail[:4000], "emb": embed(f"{action} {summary}")})
        return sid

    def _symbol(self, conn, symbol_id: str) -> dict:
        row = conn.execute("MATCH (s:Symbol {id: $id}) RETURN s.id AS id, s.file AS file, s.qname AS qname, "
                           "s.kind AS kind", {"id": symbol_id}).single()
        if row is None:
            raise ToolError(f"unknown symbol {symbol_id!r}")
        return row.data()

    def _result(self, seq: int, step_id: str, **extra) -> dict:
        return {"seq": seq, "step_id": step_id, "head_seq": self.seq, **extra}

    # ----- read tools ---------------------------------------------------------------------
    def get_schema(self) -> dict:
        def job(conn):
            labels = {r["label"]: conn.execute(f"MATCH (n:`{r['label']}`) RETURN count(n) AS c").single()["c"]
                      for r in (x.data() for x in conn.execute("CALL db.labels() YIELD label RETURN label").fetchall())}
            rels = [r["relationshipType"] for r in (x.data() for x in conn.execute(
                "CALL db.relationshipTypes() YIELD relationshipType RETURN relationshipType").fetchall())]
            return {"labels": labels, "relationship_types": sorted(rels)}
        out = self._db(job)
        out["schema"] = SCHEMA_DOC
        out["head_seq"] = self.seq
        return out

    def read_cypher(self, statement: str, parameters: dict | None = None, max_rows: int = MAX_ROWS) -> dict:
        """Run a read-only statement. Writes are refused by keyword check and rolled back regardless."""
        if not is_read_only(statement):
            raise ToolError("read_cypher is read-only: write keywords are not allowed")
        max_rows = max(1, min(int(max_rows), 1000))

        def job(conn):
            conn.autocommit = False
            conn.statement_timeout = 10
            try:
                cur = conn.execute(statement, parameters or {})
                fetched = cur.fetchmany(max_rows + 1)
                rows = [jsonable(r.data()) for r in fetched[:max_rows]]
                summary = cur.consume()
                plan = jsonable(summary.plan) if statement.lstrip().upper().startswith(("EXPLAIN", "PROFILE")) else None
                counters = getattr(summary, "counters", None)
                wrote = counters is not None and any(
                    getattr(counters, k, 0) for k in ("nodes_created", "relationships_created", "properties_set"))
                if wrote:
                    raise ToolError("read_cypher is read-only: statement attempted a write (rolled back)")
                return {"columns": list(cur.keys()) if hasattr(cur, "keys") else [], "rows": rows,
                        "row_count": len(rows), "truncated": len(fetched) > max_rows, "plan": plan}
            finally:
                conn.rollback()
                conn.statement_timeout = None
                conn.autocommit = True
        try:
            out = self._db(job)
        except ToolError:
            raise
        except Exception as exc:  # noqa: BLE001 - surfaced to the caller as a tool error
            raise ToolError(f"{type(exc).__name__}: {exc}") from exc
        out["head_seq"] = self.seq
        if out["plan"] is None:
            del out["plan"]
        return out

    def blast_radius(self, symbol_id: str, hops: int = BLAST_HOPS) -> dict:
        hops = max(0, min(int(hops), 6))
        return self._db(lambda conn: queries.blast_radius(conn, symbol_id, hops))

    def similar_incidents(self, text: str, k: int = 3) -> dict:
        k = max(1, min(int(k), 10))
        return self._db(lambda conn: queries.similar_incidents(conn, embed(text), k))

    def get_source(self, symbol_id: str) -> dict:
        sym = self._db(lambda conn: self._symbol(conn, symbol_id))
        text = edits.read_text(self.target / sym["file"])
        loc = edits.locate(text, sym["file"], sym["qname"])
        return {"symbol_id": symbol_id, "file": sym["file"], "line_start": loc.start, "line_end": loc.end,
                "source": edits.source_of(text, loc), "head_seq": self.seq}

    # ----- write tools --------------------------------------------------------------------
    def record_inspection(self, agent: str, symbol_ids: list[str], note: str = "") -> dict:
        self._check_agent(agent)
        if not symbol_ids or len(symbol_ids) > 50:
            raise ToolError("symbol_ids must hold 1 to 50 ids")
        with self._write_lock:
            known = self._db(lambda c: [r["id"] for r in (x.data() for x in c.execute(
                "UNWIND $ids AS i MATCH (s:Symbol {id: i}) RETURN s.id AS id", {"ids": symbol_ids}).fetchall())])
            unknown = sorted(set(symbol_ids) - set(known))
            if unknown:
                raise ToolError(f"unknown symbols: {unknown}")
            seq = self.seq + 1

            def work(conn):
                sid = self._step(conn, seq, agent, "inspect", "ok", note or f"inspected {len(known)} symbols")
                conn.execute("MATCH (st:Step {id: $sid}) UNWIND $ids AS i MATCH (s:Symbol {id: i}) "
                             "CREATE (st)-[:INSPECTED {seq: $seq}]->(s)", {"sid": sid, "ids": known, "seq": seq})
                return sid
            sid = self._txn(work)
            self.seq = seq
            return self._result(seq, sid, inspected=known)

    def record_test_run(self, agent: str, scope: str = "all") -> dict:
        self._check_agent(agent)
        if scope not in ("all", "") and not SELECTOR_RE.match(scope):
            raise ToolError("scope must be 'all' or a test path/node id under tests/")
        with self._write_lock:
            res = run_pytest(self.target, None if scope in ("all", "") else [scope], timeout=120)
            parsed = parse_failures(res.output)
            seq = self.seq + 1
            fails = []
            for i, nodeid in enumerate(sorted(parsed), 1):
                fails.append({"id": f"fail-{seq:04d}-{i}", "nodeid": nodeid, "msg": parsed[nodeid]["message"],
                              "stack": parsed[nodeid]["stack"],
                              "emb": embed(parsed[nodeid]["message"] + " " + parsed[nodeid]["stack"])})
            n_failed = len(fails)
            outcome = res.outcome()
            scope_label = scope or "all"
            summary = (f"ran {scope_label}: {res.passed} passed, {n_failed} failed"
                       + (f" ({outcome}, pytest exit {res.returncode})" if outcome in ("inconclusive", "no coverage") else ""))
            trid = f"testrun-{seq:04d}"

            def work(conn):
                sid = self._step(conn, seq, agent, "run_tests", outcome, summary, res.output[-1500:] if outcome != "passed" else "")
                conn.execute("MATCH (st:Step {id: $sid}) CREATE (st)-[:RAN {seq: $seq}]->(:TestRun "
                             "{id: $trid, seq: $seq, scope: $scope, passed: $p, failed: $f})",
                             {"sid": sid, "seq": seq, "trid": trid, "scope": scope_label, "p": res.passed, "f": n_failed})
                if fails:
                    conn.execute(
                        "UNWIND $fails AS f MATCH (tr:TestRun {id: $trid}), (tc:TestCase {id: f.nodeid}) "
                        "CREATE (tr)-[:FAILED {seq: $seq}]->(tf:TestFailure {id: f.id, seq: $seq, nodeid: f.nodeid, "
                        "error_msg: f.msg, stack: f.stack, stack_embedding: vector(f.emb, " + str(EMBED_DIM) + ", FLOAT32)})"
                        "-[:FAILURE_OF {seq: $seq}]->(tc)", {"fails": fails, "trid": trid, "seq": seq})
                    queries.link_similar_incidents(conn, [f["id"] for f in fails], seq)
                return sid
            sid = self._txn(work)
            self.seq = seq
            return self._result(seq, sid, outcome=outcome, passed=res.passed, failed=n_failed, test_run_id=trid,
                                failures=[{"id": f["id"], "nodeid": f["nodeid"], "message": f["msg"]} for f in fails])

    def hypothesize(self, agent: str, text: str, confidence: float, explains_failure_ids: list[str]) -> dict:
        self._check_agent(agent)
        if not 0.0 <= float(confidence) <= 1.0:
            raise ToolError("confidence must be between 0 and 1")
        if not text.strip():
            raise ToolError("text is empty")
        with self._write_lock:
            if explains_failure_ids:
                found = self._db(lambda c: c.execute("UNWIND $ids AS i MATCH (f:TestFailure {id: i}) RETURN count(f) AS c",
                                                     {"ids": explains_failure_ids}).single()["c"])
                if found != len(set(explains_failure_ids)):
                    raise ToolError("explains_failure_ids contains an unknown TestFailure id")
            seq = self.seq + 1
            rcid = f"rootcause-{seq:04d}"

            def work(conn):
                sid = self._step(conn, seq, agent, "hypothesize", "ok", f"[{float(confidence):.2f}] {text}")
                conn.execute("MATCH (st:Step {id: $sid}) CREATE (st)-[:HYPOTHESIZED {seq: $seq}]->(:RootCause "
                             "{id: $rc, seq: $seq, text: $text, confidence: $conf})",
                             {"sid": sid, "seq": seq, "rc": rcid, "text": text, "conf": float(confidence)})
                if explains_failure_ids:
                    conn.execute("MATCH (rc:RootCause {id: $rc}) UNWIND $ids AS i MATCH (f:TestFailure {id: i}) "
                                 "CREATE (rc)-[:EXPLAINS {seq: $seq}]->(f)",
                                 {"rc": rcid, "ids": list(set(explains_failure_ids)), "seq": seq})
                return sid
            sid = self._txn(work)
            self.seq = seq
            return self._result(seq, sid, root_cause_id=rcid)

    def lock_invariant(self, agent: str, symbol_id: str, statement: str, test_nodeid: str) -> dict:
        self._check_agent(agent)
        if not statement.strip():
            raise ToolError("statement (the reason for the lock) is empty")
        if not SELECTOR_RE.match(test_nodeid) or "::" not in test_nodeid:
            raise ToolError("test_nodeid must be a test node id such as tests/test_x.py::test_y")
        with self._write_lock:
            self._db(lambda c: self._symbol(c, symbol_id))
            if not self._db(lambda c: c.execute("MATCH (t:TestCase {id: $t}) RETURN count(t) AS c",
                                                {"t": test_nodeid}).single()["c"]):
                raise ToolError(f"unknown test {test_nodeid!r}")
            res = run_pytest(self.target, [test_nodeid], timeout=60)
            seq = self.seq + 1
            if res.outcome([test_nodeid]) != "passed":
                def refuse(conn):
                    return self._step(conn, seq, agent, "lock_invariant", "refused",
                                      f"refused to lock {symbol_id}: {test_nodeid} is not currently passing", res.output[-1500:])
                sid = self._txn(refuse)
                self.seq = seq
                return self._result(seq, sid, locked=False,
                                    message=f"refused: {test_nodeid} does not currently pass, so it cannot protect anything")
            invid = f"inv-{seq:04d}"

            def work(conn):
                sid = self._step(conn, seq, agent, "lock_invariant", "ok", f"locked {symbol_id}: {statement}")
                conn.execute(
                    "MATCH (st:Step {id: $sid}), (sym:Symbol {id: $sym}) "
                    "CREATE (st)-[:LOCKED {seq: $seq}]->(i:Invariant {id: $inv, seq: $seq, statement: $stmt, "
                    "test_nodeid: $test, locked_by: $agent, active: true})-[:PROTECTS {seq: $seq}]->(sym)",
                    {"sid": sid, "sym": symbol_id, "seq": seq, "inv": invid, "stmt": statement, "test": test_nodeid,
                     "agent": agent})
                return sid
            sid = self._txn(work)
            self.seq = seq
            return self._result(seq, sid, locked=True, invariant_id=invid)

    # ----- the guard ------------------------------------------------------------------------
    def propose_edit(self, agent: str, symbol_id: str, new_source: str, rationale: str, base_seq: int) -> dict:
        self._check_agent(agent)
        base_seq = int(base_seq)
        if len(new_source) > 20000:
            raise ToolError("new_source is too large")
        with self._write_lock:
            sym = self._db(lambda c: self._symbol(c, symbol_id))
            seq = self.seq + 1
            summary_prefix = f"propose edit {symbol_id}"

            # 0. CLAIM_HELD: another session holds a live claim on this file. Refused before anything is read or written.
            holder = self._db(lambda c: self._claim_holder(c, sym["file"], agent))
            if holder:
                msg = (f"REFUSED: CLAIM_HELD\n{sym['file']} is claimed by {holder['session']} until {holder['expires_at']}. The working tree was not touched. "
                       f"Edit another file, or ask {holder['session']} to release the claim.")

                def held(conn):
                    sid = self._step(conn, seq, agent, "propose_edit", "refused", f"{summary_prefix}: CLAIM_HELD by {holder['session']}", msg)
                    conn.execute("MATCH (st:Step {id: $sid}), (sym:Symbol {id: $sym}) CREATE (st)-[:PROPOSED {seq: $seq}]->(sym)", {"sid": sid, "sym": symbol_id, "seq": seq})
                    return sid
                sid = self._txn(held)
                self.seq = seq
                return self._result(seq, sid, accepted=False, kind="CLAIM_HELD", message=msg, held_by=holder)

            # 1. STALE_BASE
            stale = self._db(lambda c: [r.data() for r in c.execute(
                "MATCH (st:Step)-[m:MODIFIED]->(:Symbol {id: $id}) WHERE m.seq > $base "
                "RETURN st.id AS step, m.seq AS seq ORDER BY m.seq DESC LIMIT 1", {"id": symbol_id, "base": base_seq}).fetchall()])
            if stale:
                cur = stale[0]
                msg = (f"REJECTED by guard: STALE_BASE\n"
                       f"{symbol_id} was modified at seq {cur['seq']} ({cur['step']}) after your base_seq {base_seq}. "
                       f"Re-read the symbol (get_source) and re-propose against base_seq {self.seq}.")

                def work(conn):
                    sid = self._step(conn, seq, agent, "propose_edit", "rejected",
                                     f"{summary_prefix}: STALE_BASE (base {base_seq}, current {cur['seq']})", msg)
                    conn.execute(
                        "MATCH (st:Step {id: $sid}), (sym:Symbol {id: $sym}), (prev:Step {id: $prev}) "
                        "CREATE (st)-[:PROPOSED {seq: $seq}]->(sym), "
                        "(st)-[:CONFLICTS_WITH {seq: $seq, kind: 'STALE_BASE', base_seq: $base, current_seq: $cur}]->(prev)",
                        {"sid": sid, "sym": symbol_id, "prev": cur["step"], "seq": seq, "base": base_seq, "cur": cur["seq"]})
                    return sid
                sid = self._txn(work)
                self.seq = seq
                return self._result(seq, sid, accepted=False, kind="STALE_BASE", message=msg)

            # validate the edit and compute the new file text
            path = self.target / sym["file"]
            old_text = edits.read_text(path)
            try:
                new_text, before_hash, after_hash = edits.replace_symbol(old_text, sym["file"],
                                                                         sym["qname"], new_source)
            except edits.EditError as exc:
                msg = f"REJECTED by guard: INVALID_EDIT\n{exc}"

                def invalid(conn):
                    sid = self._step(conn, seq, agent, "propose_edit", "rejected", f"{summary_prefix}: INVALID_EDIT", msg)
                    conn.execute("MATCH (st:Step {id: $sid}), (sym:Symbol {id: $sym}) CREATE (st)-[:PROPOSED {seq: $seq}]->(sym)",
                                 {"sid": sid, "sym": symbol_id, "seq": seq})
                    return sid
                sid = self._txn(invalid)
                self.seq = seq
                return self._result(seq, sid, accepted=False, kind="INVALID_EDIT", message=msg)

            # 2. blast radius and active invariants   3. test selection
            plan = self._db(lambda c: queries.guard_plan(c, symbol_id, BLAST_HOPS))
            selected = plan["selected_tests"]

            # 4. dry run on a scratch copy with the edit applied
            dry = None
            if selected:
                with tempfile.TemporaryDirectory(prefix="bbx-dry-") as tmp:
                    scratch = Path(tmp) / "tree"
                    shutil.copytree(self.target, scratch, ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"))
                    edits.write_text(scratch / sym["file"], new_text)
                    dry = run_pytest(scratch, selected, timeout=DRY_RUN_TIMEOUT)
            failing = set(dry.failed) | set(dry.errors) if dry else set()
            failure_info = parse_failures(dry.output) if dry else {}

            outcome = dry.outcome(selected) if dry else "no coverage"
            if outcome in ("inconclusive", "no coverage"):
                reason = ("no tests selected" if not selected else
                          "pytest timed out" if dry.timed_out else
                          f"pytest exited {dry.returncode} without completing the selected tests")
                msg = f"PENDING: {symbol_id}. Dry run: {outcome} ({reason})."

                def pending(conn):
                    sid = self._step(conn, seq, agent, "propose_edit", "pending", summary_prefix, msg)
                    conn.execute("MATCH (st:Step {id: $sid}), (sym:Symbol {id: $sym}) "
                                 "CREATE (st)-[:PROPOSED {seq: $seq}]->(sym)",
                                 {"sid": sid, "sym": symbol_id, "seq": seq})
                    return sid
                sid = self._txn(pending)
                self.seq = seq
                return self._result(seq, sid, accepted=False, kind="PENDING", dry_run=outcome, message=msg)

            # 5. invariant breach?
            breaches = [inv for inv in plan["invariants"] if inv["test_nodeid"] in failing]
            if breaches:
                for b in breaches:
                    b["failure"] = failure_info.get(b["test_nodeid"], {}).get("message", "test failed")
                    b["explanation"] = queries.explain_breach(b)
                lines = [f"REJECTED by guard: INVARIANT_BREACH",
                         f"Editing {symbol_id} would break {len(breaches)} locked invariant(s). "
                         f"Dry run: {len(selected)} graph-selected tests, {len(failing)} failed."]
                for b in breaches:
                    lines.append(b["explanation"])
                msg = "\n".join(lines)

                def work(conn):
                    sid = self._step(conn, seq, agent, "propose_edit", "rejected",
                                     f"{summary_prefix}: INVARIANT_BREACH on {', '.join(b['symbol'] for b in breaches)}", msg)
                    conn.execute("MATCH (st:Step {id: $sid}), (sym:Symbol {id: $sym}) CREATE (st)-[:PROPOSED {seq: $seq}]->(sym)",
                                 {"sid": sid, "sym": symbol_id, "seq": seq})
                    for b in breaches:
                        conn.execute(
                            "MATCH (st:Step {id: $sid}), (i:Invariant {id: $inv}) "
                            "CREATE (st)-[:BLOCKED_BY {seq: $seq, kind: 'INVARIANT_BREACH', hops: $hops, "
                            "failing_test: $test, path: $path, explanation: $expl}]->(i)",
                            {"sid": sid, "inv": b["id"], "seq": seq, "hops": b["hops"], "test": b["test_nodeid"],
                             "path": b["chain"], "expl": b["explanation"]})
                    return sid
                sid = self._txn(work)
                self.seq = seq
                return self._result(seq, sid, accepted=False, kind="INVARIANT_BREACH", dry_run=outcome, message=msg,
                                    blocked_by=[{"invariant": b["id"], "symbol": b["symbol"], "hops": b["hops"],
                                                 "failing_test": b["test_nodeid"], "path": b["chain"],
                                                 "locked_by": b["locked_by"], "locked_at_seq": b["locked_seq"]}
                                                for b in breaches])

            # 6. apply to the real working tree and record MODIFIED
            edits.write_text(path, new_text)
            collateral = sorted(failing)
            msg = (f"ACCEPTED: {symbol_id} edited. Dry run ran {len(selected)} graph-selected tests across "
                   f"{len(plan['invariants'])} active invariant(s) in the blast radius; "
                   f"{len(collateral)} still failing among them." if collateral else
                   f"ACCEPTED: {symbol_id} edited. Dry run ran {len(selected)} graph-selected tests; all passed.")

            def work(conn):
                sid = self._step(conn, seq, agent, "propose_edit", "accepted", f"{summary_prefix}: {rationale}", msg)
                conn.execute("MATCH (st:Step {id: $sid}), (sym:Symbol {id: $sym}) "
                             "CREATE (st)-[:PROPOSED {seq: $seq}]->(sym), "
                             "(st)-[:MODIFIED {seq: $seq, before_hash: $b, after_hash: $a}]->(sym)",
                             {"sid": sid, "sym": symbol_id, "seq": seq, "b": before_hash, "a": after_hash})
                return sid
            try:
                sid = self._txn(work)
            except BaseException:
                edits.write_text(path, old_text)  # the graph write failed: do not leave an unrecorded edit behind
                raise
            self.seq = seq
            return self._result(seq, sid, accepted=True, kind="ACCEPTED", dry_run=outcome, message=msg, still_failing=collateral)
