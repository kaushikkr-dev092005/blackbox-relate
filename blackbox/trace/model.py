"""Schema, canonical hashing and deterministic test-output handling for the causal trace store.

See docs/SCHEMA.md for the graph model and docs/CAUSALITY.md for the rules that create DERIVED_FROM edges.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field

SCHEMA = "blackbox-trace/1"
GENESIS = "0" * 64

LABELS = ["Run", "Agent", "Event", "File", "FileVersion", "Test", "Loop", "Assessment"]
KINDS = ["message", "tool_call", "tool_result", "file_read", "file_write", "test_run", "commit", "error"]


def ensure_schema(conn) -> None:
    for label in LABELS:
        conn.execute(f"CREATE CONSTRAINT trace_{label.lower()}_id IF NOT EXISTS FOR (n:{label}) REQUIRE n.id IS UNIQUE")
    conn.execute("CREATE INDEX trace_event_run IF NOT EXISTS FOR (e:Event) ON (e.run)")
    conn.execute("CREATE INDEX trace_event_ekey IF NOT EXISTS FOR (e:Event) ON (e.ekey)")


def sha256(text: str | bytes) -> str:
    data = text.encode("utf-8") if isinstance(text, str) else text
    return hashlib.sha256(data).hexdigest()


def canonical_json(obj) -> str:
    """The canonical form hashed into the chain: UTF-8 JSON, keys sorted, no insignificant whitespace, no ASCII escaping."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def chain_core(ev: dict) -> dict:
    """The fields covered by an event's hash. Timing (`ts`, `duration_ms`) is a measurement, not content, and is excluded
    so that re-running a deterministic scenario reproduces the same chain."""
    return {
        "run": ev["run"], "seq": ev["seq"], "kind": ev["kind"], "agent": ev["agent"], "step": ev["step"], "ekey": ev["ekey"],
        "name": ev["name"], "status": ev["status"], "payload_hash": ev["payload_hash"],
        "parents": sorted(ev["parents"]), "reads": sorted(ev["reads"]), "wrote": ev["wrote"],
    }


def chain_hash(ev: dict, prev_hash: str) -> str:
    return sha256(canonical_json(chain_core(ev)) + prev_hash)


# ---------------------------------------------------------------------------------------------- test output
_ADDR = re.compile(r"0x[0-9a-fA-F]{6,}")
_TIME = re.compile(r"\bin \d+(\.\d+)?s\b")


def normalise(text: str, workspace: str) -> str:
    """Make tool output reproducible across machines: no workspace path, no addresses, no timings, forward slashes."""
    text = text.replace(workspace, "<ws>").replace(workspace.replace("\\", "/"), "<ws>")
    text = text.replace("\\", "/")
    text = _ADDR.sub("0x...", text)
    text = _TIME.sub("in <t>s", text)
    return text


@dataclass
class TestOutcome:
    passed: list[str] = field(default_factory=list)
    failed: dict[str, str] = field(default_factory=dict)  # nodeid -> one-line message
    summary: str = ""

    @property
    def green(self) -> bool:
        return not self.failed

    def results(self) -> dict[str, str]:
        out = {n: "pass" for n in self.passed}
        out.update({n: "fail" for n in self.failed})
        return out

    def payload(self) -> str:
        lines = [f"{len(self.passed)} passed, {len(self.failed)} failed"]
        lines += [f"FAILED {n}: {m}" for n, m in sorted(self.failed.items())]
        return "\n".join(lines)


_RESULT_LINE = re.compile(r"^(PASSED|FAILED|ERROR) (\S+?::\S+?)(?: - (.*))?$")
_LINE_ERR = re.compile(r"^(?:.*?):\d+: (.*)$")


def parse_pytest(output: str, workspace: str) -> TestOutcome:
    out = TestOutcome()
    one_line_errors: list[str] = []
    for raw in output.splitlines():
        line = raw.strip()
        m = _RESULT_LINE.match(line)
        if m:
            kind, nodeid, msg = m.groups()
            nodeid = nodeid.replace("\\", "/")
            if kind == "PASSED":
                out.passed.append(nodeid)
            else:
                out.failed[nodeid] = normalise((msg or "test failed"), workspace).strip()
        elif _LINE_ERR.match(line) and ("Error" in line or "assert" in line):
            one_line_errors.append(normalise(line, workspace))
    # `--tb=line` prints "<file>:<line>: <error>"; prefer it over the truncated summary text when available
    for nodeid in list(out.failed):
        if out.failed[nodeid] in ("test failed", "") and one_line_errors:
            out.failed[nodeid] = one_line_errors[0]
    out.summary = normalise(output.strip().splitlines()[-1] if output.strip() else "", workspace)
    out.passed.sort()
    return out
