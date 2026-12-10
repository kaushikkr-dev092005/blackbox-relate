"""Import an ordered edit log without executing its contents."""
import json
from pathlib import Path

from blackbox.trace.engine import Engine, R_DATAFLOW, R_VERSION, Scenario, Step
from blackbox.trace.model import canonical_json
from blackbox.trace.recorder import persist


EDIT_BASES = """
MATCH (w:Event {run: $run, kind: 'file_write'})-[:WROTE]->(out:FileVersion)-[:SUPERSEDES]->(before:FileVersion)
OPTIONAL MATCH (w)-[:READ]->(base:FileVersion)
OPTIONAL MATCH (w)-[:DERIVED_FROM {rule: 'dataflow'}]->(r:Event {kind: 'file_read'})
OPTIONAL MATCH (r)-[:READ]->(observed:FileVersion)
RETURN w.seq AS edit, w.agent AS agent, out.path AS file, r.seq AS read_seq,
       observed.version_no AS observed_version, base.version_no AS base_version, before.version_no AS previous_head,
       CASE WHEN observed.id IS NULL OR base.id IS NULL THEN 'insufficient evidence'
            WHEN base.id = before.id THEN 'current read' ELSE 'outdated read' END AS finding
ORDER BY edit"""


def import_trace(source: Path, run: str, store, idempotent: bool = False) -> dict:
    """Import an ordered edit log as run `run`. With `idempotent`, importing the same log again is a no-op (the run's chain head is
    compared), so a retry after an interruption never duplicates events; a DIFFERENT log under the same run id is still refused."""
    doc = json.loads(source.read_text(encoding="utf-8-sig"))
    return import_document(doc, run, store, idempotent)


def import_document(doc, run: str, store, idempotent: bool = False) -> dict:
    if not isinstance(doc, dict) or doc.get("format") != "blackbox-edits/1":
        raise ValueError("expected format blackbox-edits/1")
    files, events = doc.get("initial_files"), doc.get("events")
    if not isinstance(files, dict) or not all(p and isinstance(v, str) for p, v in files.items()):
        raise ValueError("initial_files must map paths to initial text")
    if not isinstance(events, list) or not events:
        raise ValueError("events must be a nonempty array")
    engine = Engine(Scenario("blackbox-edits/1", False, files))
    for seq, event in enumerate(events, 1):
        try:
            _append(engine, seq, event)
        except ValueError as exc:
            raise ValueError(f"event {seq}: {exc}") from exc
    if idempotent:
        from blackbox.store import open_store
        from blackbox.trace.recorder import event_rows
        _, head = event_rows(run, engine)
        conn = open_store(store)
        try:
            row = conn.execute("MATCH (r:Run {id: $r}) RETURN r.head_hash AS head, r.events AS n", {"r": run}).fetchone()
        finally:
            conn.close()
        if row is not None and row["head"] == head:
            return {"run": run, "events": row["n"], "head_hash": head, "imported": False}
    summary = persist(engine, run, store, kind="imported", description="Ordered file reads and writes")
    return {**summary, "imported": True}


def _append(engine, seq, event):
    if not isinstance(event, dict):
        raise ValueError("expected an event object")
    kind, path, agent = (event.get(key) for key in ("kind", "path", "agent"))
    if kind not in ("read", "write") or not isinstance(agent, str) or not agent.strip():
        raise ValueError("expected read or write and an agent name")
    if not isinstance(path, str) or path not in engine.files:
        raise ValueError("path must appear in initial_files")
    head = engine.head(path)
    field = "observed_version" if kind == "read" else "base_version"
    number = event.get(field)
    version = None
    if number is not None:
        if type(number) is not int or not 0 <= number <= head.no:
            raise ValueError(f"{field} must name an existing version of {path}")
        version = engine.versions[path][number]
    reads = [version.id] if version else []
    parents = []
    wrote = None
    if kind == "read":
        if version and version.writer_seq:
            parents.append((version.writer_seq, R_VERSION))
    else:
        ref = event.get("read_seq")
        if ref is not None:
            if type(ref) is not int or not 1 <= ref < seq:
                raise ValueError("read_seq must reference an earlier event")
            read = engine.events[ref - 1]
            if (read.kind, read.name, read.agent) != ("file_read", path, agent):
                raise ValueError("read_seq must reference this agent's read of this file")
            if reads and read.reads and reads != read.reads:
                raise ValueError("base_version conflicts with the referenced read")
            parents.append((ref, R_DATAFLOW))
        if not isinstance(event.get("content"), str):
            raise ValueError("write requires the resulting file content")
        wrote = engine.new_version(path, event["content"], seq).id
    step = Step(str(seq), agent, kind)
    engine.emit(step, "import", "file_" + kind, path, "ok", canonical_json(event), parents,
                reads=reads, wrote=wrote)
