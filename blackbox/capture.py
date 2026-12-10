"""Capture what a coding session ACTUALLY read and wrote, through an instrumented read/edit tool.

A native transcript says "the agent edited server.conf". It does not say which bytes the agent had seen when it did. A Git parent or a
timestamp cannot say it either: two agents on one working tree can both branch from the same commit and still have read different bytes.
So the read itself is instrumented. `CaptureWorkspace.read_file` returns the content together with a **version token** (path, version
number, content hash) and writes a `read` record at the moment of the read. `edit_file` takes that token back, so the base the agent
declares is checkable against what the tool recorded, and records the previous head, the resulting bytes and the outcome.

Every field of a record carries one label, so the four kinds of evidence are never confused:

    recorded   observed by this tool at the moment it happened (the version a read returned, the head before a write, the result hash)
    declared   supplied by the agent (the token it says it based an edit on; a free-text intent)
    heuristic  inferred by a rule (a candidate prior edit found by matching lines); never used as the base of an edit
    rerun      produced by replaying captured tool actions again

Changes made by anything other than this tool (an editor, `sed`, `git checkout`) are seen as a changed hash the next time the tool
touches the file. They get a version of their own and the writer `unknown`: attribution is lost and says so, never guessed.

Log format `blackbox-capture/1` is JSON lines, one record per tool call, in the order the tool served them.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import subprocess
import sys
import threading
from pathlib import Path

FORMAT = "blackbox-capture/1"
UNKNOWN = "unknown"
LABELS = ("recorded", "declared", "heuristic", "rerun")


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def token_of(path: str, version: int, digest: str) -> str:
    return f"{path}@v{version}:{digest[:12]}"


_TOKEN = re.compile(r"^(?P<path>.+)@v(?P<v>\d+):(?P<h>[0-9a-f]{12})$")


class CaptureError(ValueError):
    pass


class CaptureWorkspace:
    """A working tree plus a log. One instance serves every session of one run, so versions are global per path."""

    def __init__(self, root: Path | str, log: Path | str, tool: dict | None = None):
        self.root = Path(root).resolve()
        self.log_path = Path(log)
        self._lock = threading.RLock()
        self.writable: tuple[str, ...] | None = None     # an experiment can restrict edits to these path prefixes
        self._versions: dict[str, list[dict]] = {}       # path -> [{no, sha, content, writer, event}]
        self._n = 0
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        if self.log_path.exists():
            self.log_path.unlink()
        self._append({"kind": "header", "format": FORMAT, "root_name": self.root.name, "tool": tool or {}, "labels": list(LABELS)})

    # ------------------------------------------------------------------------------------------ plumbing
    def _append(self, rec: dict) -> dict:
        with self._lock:
            rec = {"i": self._n, "ts": dt.datetime.now(dt.timezone.utc).isoformat(timespec="milliseconds"), **rec}
            self._n += 1
            with open(self.log_path, "a", encoding="utf-8", newline="\n") as fh:
                fh.write(json.dumps(rec, sort_keys=True, ensure_ascii=False) + "\n")
            return rec

    def _resolve(self, path: str) -> Path:
        p = (self.root / path).resolve()
        if self.root not in p.parents and p != self.root or not path or path.startswith(("/", "\\")):
            raise CaptureError(f"{path!r} is outside the workspace")
        return p

    def _head(self, path: str) -> dict | None:
        vs = self._versions.get(path)
        return vs[-1] if vs else None

    def _observe(self, session: str, path: str, text: str) -> dict:
        """Bring the version list in line with the bytes now on disk. A change nobody here made becomes version N+1 written by `unknown`."""
        head, digest = self._head(path), sha(text)
        if head is None:
            rec = self._append({"kind": "snapshot", "path": path, "version": 0, "sha256": digest, "content": text, "noticed_by": session,
                                "label": {"content": "recorded", "meaning": "the file as it was the first time this tool saw it (version 0)"}})
            v = {"no": 0, "sha": digest, "content": text, "writer": "initial", "event": rec["i"]}
            self._versions[path] = [v]
            return v
        if head["sha"] != digest:
            rec = self._append({"kind": "untracked_change", "path": path, "session": UNKNOWN, "noticed_by": session,
                                "before": {"version": head["no"], "sha256": head["sha"]}, "after": {"version": head["no"] + 1, "sha256": digest},
                                "content": text, "label": {"attribution": "recorded", "writer": "unknown"},
                                "note": "the file changed outside this tool; the writer cannot be attributed"})
            v = {"no": head["no"] + 1, "sha": digest, "content": text, "writer": UNKNOWN, "event": rec["i"]}
            self._versions[path].append(v)
            return v
        return head

    # ------------------------------------------------------------------------------------------ tools
    def read_file(self, session: str, path: str) -> dict:
        """Read `path` for `session`. The answer carries the version token to cite when editing."""
        with self._lock:
            try:
                p = self._resolve(path)
                text = p.read_text(encoding="utf-8")
            except (CaptureError, OSError, UnicodeDecodeError) as exc:
                self._append({"kind": "read", "session": session, "path": path, "ok": False, "error": str(exc), "label": {"result": "recorded"}})
                raise CaptureError(str(exc)) from exc
            v = self._observe(session, path, text)
            tok = token_of(path, v["no"], v["sha"])
            rec = self._append({"kind": "read", "session": session, "path": path, "ok": True, "version": v["no"], "sha256": v["sha"], "token": tok,
                                "label": {"version": "recorded", "sha256": "recorded", "session": "recorded"}})
            return {"content": text, "version": v["no"], "token": tok, "event": rec["i"]}

    def edit_file(self, session: str, path: str, content: str, base_token: str | None = None, intent: str = "") -> dict:
        """Replace the whole file. `base_token` is what the agent says it started from (declared); the head before the write is recorded."""
        with self._lock:
            declared = None
            fail = None
            try:
                p = self._resolve(path)
                if self.writable is not None and not path.startswith(self.writable):
                    raise CaptureError(f"{path} is not writable in this run (writable: {', '.join(self.writable)})")
                before_text = p.read_text(encoding="utf-8") if p.exists() else ""      # a file that does not exist yet starts as empty text
                head = self._observe(session, path, before_text)
                if base_token is not None:
                    m = _TOKEN.match(base_token)
                    if not m or m["path"] != path:
                        fail = f"the base token {base_token!r} does not name {path}"
                    else:
                        declared = int(m["v"])
                        known = [v for v in self._versions.get(path, []) if v["no"] == declared and v["sha"].startswith(m["h"])]
                        if not known:
                            fail = f"the base token {base_token!r} matches no version this tool served"
            except (CaptureError, OSError, UnicodeDecodeError) as exc:
                head, fail = None, str(exc)
            rec = {"kind": "edit", "session": session, "path": path, "ok": fail is None,
                   "base": {"token": base_token, "version": declared}, "head_before": ({"version": head["no"], "sha256": head["sha"]} if head else None),
                   "intent": intent, "label": {"base": "declared", "intent": "declared", "head_before": "recorded", "result": "recorded", "session": "recorded"}}
            if fail:
                rec["error"] = fail
                self._append(rec)
                raise CaptureError(fail)
            p.parent.mkdir(parents=True, exist_ok=True)
            with open(p, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(content)
            no = head["no"] + 1
            digest = sha(content)
            rec.update({"result": {"version": no, "sha256": digest}, "content": content})
            logged = self._append(rec)
            self._versions.setdefault(path, []).append({"no": no, "sha": digest, "content": content, "writer": session, "event": logged["i"]})
            return {"version": no, "token": token_of(path, no, digest), "event": logged["i"], "head_before": rec["head_before"]}

    def run_tests(self, session: str, argv: list[str] | None = None, revision: str | None = None) -> dict:
        """Run pytest in the tree with a JUnit report, record outcomes per test id, the tree digest and (if there is one) the Git revision."""
        with self._lock:
            junit = self.log_path.with_suffix(".junit.xml")
            cmd = [sys.executable, "-m", "pytest", "-q", f"--junitxml={junit}", "-p", "no:cacheprovider", *(argv or [])]
            proc = subprocess.run(cmd, cwd=self.root, capture_output=True, text=True, encoding="utf-8", timeout=600)
            results = parse_junit(junit) if junit.exists() else {}
            tree = hashlib.sha256()
            for f in sorted(self.root.rglob("*.py")):
                if "__pycache__" not in f.parts and ".git" not in f.parts:
                    tree.update(f.relative_to(self.root).as_posix().encode() + f.read_bytes())
            rev = revision or _git_rev(self.root)
            rec = self._append({"kind": "test", "session": session, "argv": argv or [], "returncode": proc.returncode, "results": results,
                                "tree_sha256": tree.hexdigest(), "revision": rev, "label": {"results": "recorded", "revision": "recorded", "tree": "recorded"}})
            return {"event": rec["i"], "results": results, "returncode": proc.returncode, "tree_sha256": tree.hexdigest()}


def _git_rev(root: Path) -> str | None:
    out = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], capture_output=True, text=True, encoding="utf-8")
    return out.stdout.strip() if out.returncode == 0 else None


def parse_junit(path: Path) -> dict[str, str]:
    import xml.etree.ElementTree as ET
    out = {}
    for case in ET.parse(path).getroot().iter("testcase"):
        node = f"{case.get('classname', '').replace('.', '/')}.py::{case.get('name')}" if case.get("classname") else case.get("name")
        bad = any(case.find(t) is not None for t in ("failure", "error"))
        skipped = case.find("skipped") is not None
        out[node] = "skip" if skipped else "fail" if bad else "pass"
    return out


# ---------------------------------------------------------------------------------------------- log -> blackbox-edits/1
def read_log(path: Path | str) -> list[dict]:
    lines = [json.loads(x) for x in Path(path).read_text(encoding="utf-8").splitlines() if x.strip()]
    if not lines or lines[0].get("format") != FORMAT:
        raise CaptureError(f"expected a {FORMAT} log")
    return lines


def to_edits(log: list[dict]) -> dict:
    """The ordered `blackbox-edits/1` document for a capture. Only successful reads and writes become events.

    A read becomes `observed_version` (recorded). An edit becomes a write whose `base_version` is the version its token names (declared) and
    whose `read_seq` is the read of that exact token by the same session. An edit without a token has no base and stays unassessable.
    An `untracked_change` becomes a write by the agent `unknown`: the version exists, its author does not."""
    initial: dict[str, str] = {r["path"]: r["content"] for r in log if r["kind"] == "snapshot"}      # version 0 of each file, as first seen
    events: list[dict] = []
    served: dict[tuple[str, str], int] = {}               # (session, token) -> event number of that read
    for rec in log[1:]:
        kind, path = rec["kind"], rec.get("path")
        if not rec.get("ok", True) or kind in ("test", "header", "snapshot"):
            continue
        if kind == "read":
            events.append({"kind": "read", "agent": rec["session"], "path": path, "observed_version": rec["version"],
                           "provenance": {"observed_version": "recorded", "agent": "recorded"}})
            served[(rec["session"], rec["token"])] = len(events)
        elif kind == "edit":
            ev = {"kind": "write", "agent": rec["session"], "path": path, "content": rec["content"],
                  "provenance": {"content": "recorded", "agent": "recorded", "base_version": "declared", "read_seq": "recorded (the read that served the declared token)"}}
            tok = rec["base"]["token"]
            if tok is not None and (rec["session"], tok) in served and rec["base"]["version"] is not None:
                ev["base_version"] = rec["base"]["version"]
                ev["read_seq"] = served[(rec["session"], tok)]
            events.append(ev)
        elif kind == "untracked_change":
            events.append({"kind": "write", "agent": UNKNOWN, "path": path, "content": rec["content"],
                           "provenance": {"content": "recorded", "agent": "unattributed (the change happened outside the tool)"}})
    return {"format": "blackbox-edits/1", "initial_files": initial, "events": events}


def edits_from_git(repo: Path | str, paths: list[str]) -> dict:
    """What a Git history ALONE can support: who committed which bytes, in which order. It records no reads, so no edit can say which version it
    was based on. A commit's Git parent is not an agent's read: two agents can branch from one commit having read different bytes."""
    repo = str(repo)
    git = lambda *a: subprocess.run(["git", "-C", repo, *a], capture_output=True, text=True, encoding="utf-8")  # noqa: E731
    shas = git("log", "--reverse", "--format=%H%x1f%an", "--", *paths).stdout.strip().splitlines()
    initial: dict[str, str] = {}
    events: list[dict] = []
    for line in shas:
        sha_, author = line.split("\x1f")
        changed = [p for p in git("show", "--name-only", "--format=", sha_).stdout.split() if p in paths]
        for p in changed:
            if p not in initial:
                parent = git("show", f"{sha_}~1:{p}")
                initial[p] = parent.stdout if parent.returncode == 0 else ""
            events.append({"kind": "write", "agent": author, "path": p, "content": git("show", f"{sha_}:{p}").stdout,
                           "provenance": {"content": "git", "agent": "git (the committer, not necessarily the editor)", "base_version": "not recorded"}})
    return {"format": "blackbox-edits/1", "initial_files": initial, "events": events}

# ---------------------------------------------------------------------------------------------- what each source can support
def supported_claims(source: str) -> dict[str, bool]:
    """Which conclusions an import can support, by source. Used by the report and tested, so the table in the docs is not prose."""
    instrumented = source == "instrumented"
    return {
        "which bytes an agent had seen when it edited (read freshness)": instrumented,
        "which agent wrote each version": instrumented or source == "git",
        "whether a later write kept or removed an earlier change (effect at the write)": True,
        "state at the end (restored / still missing)": True,
        "attribution survives edits made outside the tool": False,
        "test outcomes at a revision": True,
    }


# ---------------------------------------------------------------------------------------------- sanitising
def scrub_report(text: str, home_hints: list[str] | None = None) -> str:
    """A raw test report made safe to publish: the machine name (JUnit records it) and any home path or user name are removed."""
    import re as _re
    text = sanitize_text(_re.sub(r'\s+hostname="[^"]*"', "", text), home_hints)
    return _re.sub(r"<(home|user|redacted:[a-z-]+)>", r"&lt;\1&gt;", text)      # the placeholders are text inside an XML report: a bare `<home>` makes the file malformed


SECRET_PATTERNS = [
    (re.compile(r"sk-[A-Za-z0-9_-]{16,}"), "<redacted:api-key>"),
    (re.compile(r"AKIA[0-9A-Z]{16}"), "<redacted:aws-key>"),
    (re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}"), "<redacted:github-token>"),
    (re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._~+/=-]{12,}"), r"\1<redacted:token>"),
    (re.compile(r"(?i)((?:password|passwd|secret|api[_-]?key|token)\s*[=:]\s*)[^\s\"',;]{4,}"), r"\1<redacted:secret>"),
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"), "<redacted:email>"),
]


def sanitize_text(text: str, home_hints: list[str] | None = None) -> str:
    """Remove secrets, e-mail addresses, home-directory paths and user names from text that is going into a bundle."""
    for pat, repl in SECRET_PATTERNS:
        text = pat.sub(repl, text)
    text = re.sub(r"(?i)[A-Za-z]:[\\/]+Users[\\/]+[^\\/\s\"']+", "<home>", text)
    text = re.sub(r"/(?:Users|home)/[^/\s\"']+", "<home>", text)
    for h in home_hints or []:
        if h:
            text = re.sub(re.escape(h), "<user>", text, flags=re.IGNORECASE)
    return text


def sanitize_log(log: list[dict], home_hints: list[str] | None = None, keep_paths: set[str] | None = None) -> list[dict]:
    """A copy of the log that is safe to publish. Records for files outside `keep_paths` are dropped (unrelated files stay out).

    Removing a secret from a file's text changes its hash, so every hash and version token is recomputed from the sanitised text and the
    references between records are rewritten to match. The bundle is therefore self-consistent, and `sanitised` says its hashes describe
    the sanitised bytes, not the originals."""
    out = []
    for rec in log:
        if keep_paths is not None and rec.get("path") is not None and rec["path"] not in keep_paths:
            continue
        out.append(json.loads(sanitize_text(json.dumps(rec, ensure_ascii=False), home_hints)))
    for i, rec in enumerate(out):
        rec["i"] = i
    digest: dict[tuple[str, int], str] = {}
    for rec in out:
        if rec["kind"] == "snapshot":
            digest[(rec["path"], rec["version"])] = sha(rec["content"])
        elif rec["kind"] == "edit" and rec.get("ok") and rec.get("result"):
            digest[(rec["path"], rec["result"]["version"])] = sha(rec["content"])
        elif rec["kind"] == "untracked_change":
            digest[(rec["path"], rec["after"]["version"])] = sha(rec["content"])
    tokens: dict[str, str] = {}
    for rec in log:                                   # old token -> new token, from the ORIGINAL log's names
        if rec["kind"] == "read" and rec.get("ok") and (rec["path"], rec["version"]) in digest:
            tokens[rec["token"]] = token_of(rec["path"], rec["version"], digest[(rec["path"], rec["version"])])
    for rec in out:
        p = rec.get("path")
        if rec["kind"] == "snapshot" or (rec["kind"] == "read" and rec.get("ok")):
            if (p, rec["version"]) in digest:
                rec["sha256"] = digest[(p, rec["version"])]
        if rec["kind"] == "read" and rec.get("ok") and (p, rec["version"]) in digest:
            rec["token"] = token_of(p, rec["version"], digest[(p, rec["version"])])
        if rec["kind"] == "edit":
            if rec.get("head_before") and (p, rec["head_before"]["version"]) in digest:
                rec["head_before"]["sha256"] = digest[(p, rec["head_before"]["version"])]
            if rec.get("result") and (p, rec["result"]["version"]) in digest:
                rec["result"]["sha256"] = digest[(p, rec["result"]["version"])]
            tok = rec.get("base", {}).get("token")
            if tok in tokens:
                rec["base"]["token"] = tokens[tok]
        if rec["kind"] == "untracked_change":
            for side in ("before", "after"):
                if (p, rec[side]["version"]) in digest:
                    rec[side]["sha256"] = digest[(p, rec[side]["version"])]
    return out
