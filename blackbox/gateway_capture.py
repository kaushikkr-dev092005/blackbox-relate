"""Gateway tools that capture reads and edits with version tokens (blackbox/capture.py holds the logic).

Through the gateway the capture also becomes an enforcement point: `edit_file` refuses a path another session holds a live claim on,
before any byte is written (the same CLAIM_HELD rule as propose_edit)."""
from __future__ import annotations

from pathlib import Path

from blackbox import capture


class CaptureMixin:
    capture_log: Path | None = None
    _capture_ws: capture.CaptureWorkspace | None = None

    def capture_workspace(self) -> capture.CaptureWorkspace:
        if self._capture_ws is None:
            log = Path(self.capture_log) if self.capture_log else Path(self.store_path).with_suffix(".capture.jsonl")
            self._capture_ws = capture.CaptureWorkspace(self.target, log, tool={"name": "blackbox gateway", "version": "capture/1"})
        return self._capture_ws

    def read_file(self, session: str, path: str) -> dict:
        """Read a file and get its version token. Cite the token in edit_file so the base of the edit is checkable."""
        self._check_agent(session)
        with self._write_lock:
            try:
                return self.capture_workspace().read_file(session, path)
            except capture.CaptureError as exc:
                raise self._tool_error(str(exc)) from exc

    def edit_file(self, session: str, path: str, content: str, base_token: str | None = None, intent: str = "") -> dict:
        """Replace a whole file. Refused when another session holds a live claim on it; the base_token is checked against what read_file served."""
        self._check_agent(session)
        if len(content) > 200_000:
            raise self._tool_error("content is too large")
        with self._write_lock:
            holder = self._db(lambda c: self._claim_holder(c, path, session))
            if holder:
                raise self._tool_error(f"CLAIM_HELD: {path} is claimed by {holder['session']} until {holder['expires_at']}; nothing was written")
            try:
                return self.capture_workspace().edit_file(session, path, content, base_token, intent)
            except capture.CaptureError as exc:
                raise self._tool_error(str(exc)) from exc
