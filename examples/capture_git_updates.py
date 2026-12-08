"""Convert consecutive single-parent Git commits on one existing text file to an edit trace."""
import argparse
import json
import re
import subprocess
from pathlib import Path


def capture(repo, path, commits):
    def git(*args):
        return subprocess.check_output(["git", "-C", str(repo), *args])

    previous = None
    events = []
    for commit in commits:
        if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", commit):
            raise ValueError("supply full commit IDs in oldest-first order")
        if git("cat-file", "-t", commit).strip() != b"commit":
            raise ValueError(f"{commit} is not a commit")
        parents = git("show", "-s", "--format=%P", commit).decode().split()
        if len(parents) != 1 or (previous and parents[0] != previous):
            raise ValueError("expected consecutive single-parent commits with available history")
        parent = parents[0]
        if not events:
            initial = git("cat-file", "blob", f"{parent}:{path}").decode("utf-8")
            content = initial
        updated = git("cat-file", "blob", f"{commit}:{path}").decode("utf-8")
        if updated == content:
            raise ValueError(f"{commit} has no content change to {path}")
        events.append({"kind": "write", "agent": git("show", "-s", "--format=%an", commit).decode().strip(),
                       "path": path, "content": updated, "git_commit": commit, "git_parent": parent,
                       "git_blob": git("rev-parse", f"{commit}:{path}").decode().strip()})
        previous, content = commit, updated
    if not events:
        raise ValueError("supply at least one commit")
    return {"format": "blackbox-edits/1", "initial_files": {path: initial}, "events": events}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("path", help="repository-relative path as stored in Git")
    parser.add_argument("commits", nargs="+")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    try:
        trace = capture(args.repo, args.path, args.commits)
        args.out.write_text(json.dumps(trace, indent=2) + "\n", encoding="utf-8", newline="\n")
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        parser.exit(2, f"capture failed: {exc}\n")
