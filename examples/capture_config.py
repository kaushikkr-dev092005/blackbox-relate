"""Capture two overlapping configuration edits. Print blackbox-edits/1 JSON to stdout."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory


def capture(directory):
    path = directory / "server.conf"
    path.write_text("workers=2\n", encoding="utf-8")
    initial = path.read_text(encoding="utf-8")
    version = 0
    events = []

    def read(agent):
        content = path.read_text(encoding="utf-8")
        events.append({"kind": "read", "agent": agent, "path": path.name, "observed_version": version})
        return len(events), version, content

    def write(agent, read_seq, base, content):
        nonlocal version
        path.write_text(content, encoding="utf-8")
        events.append({"kind": "write", "agent": agent, "path": path.name, "read_seq": read_seq,
                       "base_version": base, "content": content})
        version += 1

    release_read, release_base, release_text = read("release")
    ops_read, ops_base, ops_text = read("ops")
    write("ops", ops_read, ops_base, ops_text.replace("workers=2", "workers=4"))
    write("release", release_read, release_base, release_text + "port=8080\n")
    return {"format": "blackbox-edits/1", "initial_files": {path.name: initial}, "events": events}


if __name__ == "__main__":
    with TemporaryDirectory() as temp:
        print(json.dumps(capture(Path(temp)), indent=2))
