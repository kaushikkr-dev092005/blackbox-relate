"""Opening Relate stores from Python, with the single-writer rule explained on failure."""
from __future__ import annotations

from pathlib import Path

import relate

LOCKED_HELP = (
    "The store is locked by another process. Relate allows exactly one writer process per store, "
    "so only the Blackbox gateway opens it. Stop whatever else has it open (a running `python -m "
    "blackbox demo`/`serve`, or a `relate` CLI session) and retry. To read a store that is being "
    "written, use a directory store with `relate --read-only=live`."
)


class StoreLocked(RuntimeError):
    pass


def open_store(path: str | Path, read_only: bool = False):
    """Open (creating if needed) a store: a directory, a `.rl` file, or ':memory:'."""
    target = str(path)
    if target != ":memory:":
        Path(target).parent.mkdir(parents=True, exist_ok=True)
    try:
        if read_only:
            return relate.connect(target, read_only=True)
        return relate.connect(target)
    except relate.OperationalError as exc:
        if "locked" in str(exc).lower():
            raise StoreLocked(f"{exc}\n{LOCKED_HELP}") from exc
        raise


def rows(cursor) -> list[dict]:
    """All rows of a cursor as plain dicts (nodes, relationships and paths become dicts)."""
    return [r.data() for r in cursor.fetchall()]


def scalar(conn, statement: str, params: dict | None = None):
    row = conn.execute(statement, params or {}).single()
    return None if row is None else next(iter(row.data().values()))
