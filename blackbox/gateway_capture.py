"""Gateway tools that capture reads and edits with version tokens (blackbox/capture.py holds the logic).

Through the gateway the capture also becomes an enforcement point: `edit_file` refuses a path another session holds a live claim on,
before any byte is written (the same CLAIM_HELD rule as propose_edit)."""
from __future__ import annotations

import threading
import time
from pathlib import Path

from blackbox import capture


class CaptureMixin:
    _impact = None

    def impact_query(self, query: str, max_hops: int = 6, text: bool = False, pick: int | None = None) -> dict:
        """Read-only: callers (with hop counts and paths), public APIs reached, ranked tests with reasons, history-only co-change, and what is unknown.
        Does not change the store or any file. The index is built once per gateway from the working tree at that moment."""
        from blackbox import history, impact
        if not 1 <= int(max_hops) <= 10:
            raise self._tool_error("max_hops must be between 1 and 10")
        with self._write_lock:
            if self._impact is None:
                hist = None
                try:
                    import subprocess
                    from blackbox.store import open_store
                    top = subprocess.run(["git", "-C", str(self.target), "rev-parse", "--show-toplevel"], capture_output=True, text=True, encoding="utf-8")
                    if top.returncode == 0:
                        root = Path(top.stdout.strip()).resolve()
                        prefix = self.target.relative_to(root).as_posix()
                        hist = open_store(":memory:")
                        history.ingest(hist, root, "HEAD", "" if prefix == "." else prefix)
                except Exception:                                  # noqa: BLE001  (no Git here: the answer says history is unavailable)
                    hist = None
                self._impact = self._db(lambda c: impact.Index(self.target, "ledger", c, hist))
            return self._impact.impact(query, int(max_hops), bool(text), pick)

    capture_log: Path | None = None
    capture_writable: tuple[str, ...] | None = None
    capture_barrier: int | None = None            # a trial protocol: no edit is accepted until this many distinct sessions have read a file
    capture_barrier_timeout: float = 120.0
    _barrier_readers: set | None = None
    _barrier_cv: threading.Condition | None = None

    def _barrier(self) -> threading.Condition:
        if self._barrier_cv is None:
            self._barrier_cv, self._barrier_readers = threading.Condition(), set()
        return self._barrier_cv

    def _wait_for_barrier(self, session: str) -> dict | None:
        """Block (outside the write lock) until `capture_barrier` sessions have read. Returns what was waited for, for the log."""
        if not self.capture_barrier:
            return None
        cv = self._barrier()
        t0 = time.time()
        with cv:
            ok = cv.wait_for(lambda: len(self._barrier_readers) >= self.capture_barrier, timeout=self.capture_barrier_timeout)
            readers = sorted(self._barrier_readers)
        return {"waited_s": round(time.time() - t0, 3), "released": bool(ok), "readers": readers, "needed": self.capture_barrier}
    _capture_ws: capture.CaptureWorkspace | None = None

    def capture_workspace(self) -> capture.CaptureWorkspace:
        if self._capture_ws is None:
            log = Path(self.capture_log) if self.capture_log else Path(self.store_path).with_suffix(".capture.jsonl")
            self._capture_ws = capture.CaptureWorkspace(self.target, log, tool={"name": "blackbox gateway", "version": "capture/1"})
            if self.capture_writable:
                self._capture_ws.writable = tuple(self.capture_writable)
        return self._capture_ws

    def read_file(self, session: str, path: str) -> dict:
        """Read a file and get its version token. Cite the token in edit_file so the base of the edit is checkable."""
        self._check_agent(session)
        self.capture_workspace()._append({"kind": "request", "tool": "read_file", "session": session, "path": path, "label": {"arrival": "recorded"}})   # when the call ARRIVED, before any lock
        with self._write_lock:
            try:
                out = self.capture_workspace().read_file(session, path)
            except capture.CaptureError as exc:
                raise self._tool_error(str(exc)) from exc
        if self.capture_barrier:
            cv = self._barrier()
            with cv:
                self._barrier_readers.add(session)
                cv.notify_all()
        return out

    def edit_file(self, session: str, path: str, content: str, base_token: str | None = None, intent: str = "") -> dict:
        """Replace a whole file. Refused when another session holds a live claim on it; the base_token is checked against what read_file served."""
        self._check_agent(session)
        if len(content) > 200_000:
            raise self._tool_error("content is too large")
        self.capture_workspace()._append({"kind": "request", "tool": "edit_file", "session": session, "path": path, "label": {"arrival": "recorded"}})
        waited = self._wait_for_barrier(session)
        with self._write_lock:
            if waited is not None:
                self.capture_workspace()._append({"kind": "barrier", "session": session, "path": path, **waited, "label": {"protocol": "recorded"}})
            holder = self._db(lambda c: self._claim_holder(c, path, session))
            if holder:
                # keep the proposed patch BEFORE refusing it, so a hold can be tested afterwards as if it had landed
                self.capture_workspace()._append({"kind": "held_edit", "session": session, "path": path, "ok": False, "content": content, "base": {"token": base_token},
                                                  "held_by": holder["session"], "intent": intent, "label": {"content": "recorded", "decision": "recorded"}})
                raise self._tool_error(f"CLAIM_HELD: {path} is claimed by {holder['session']} until {holder['expires_at']}; nothing was written")
            try:
                return self.capture_workspace().edit_file(session, path, content, base_token, intent)
            except capture.CaptureError as exc:
                raise self._tool_error(str(exc)) from exc
