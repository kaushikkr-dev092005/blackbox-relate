"""Scan every commit reachable from a revision for machine-specific strings: commit metadata, messages and the contents of every file at every commit.

    python scripts/privacy_scan.py [REV] [--name NAME ...]

Names to look for: --name, BLACKBOX_SCRUB_HINTS (comma separated) and, always, this machine's login name, home folder name and host name (values are never printed).
Generic private-path patterns are always searched: a drive path under Users, /home/<name>, /Users/<name>, and a JUnit `hostname=` attribute. Placeholders such as <home> and
environment variables such as %USERPROFILE% are not findings. Exit code 0 = nothing found, 1 = findings (printed with the commit and file).
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from blackbox import milestone  # noqa: E402

# label -> (cheap regex for `git grep -E -i`, exact Python regex applied to each candidate line)
GENERIC = {
    "windows home path": (r"[A-Za-z]:[\\/]+Users[\\/]", re.compile(r"(?i)[A-Za-z]:[\\/]+Users[\\/]+(?![<%~{*$])[^\\/\s\"'<>]{2,}")),
    "unix home path": (r"/(home|Users)/", re.compile(r"/(?:home|Users)/(?![<%~{*$])[A-Za-z0-9_.-]{2,}")),
    "junit hostname attribute": (r'hostname="', re.compile(r'hostname="[A-Za-z0-9._-]+"')),
}
# names that are also ordinary words or common CI logins: matched only as part of a path, never as prose
COMMON = {"runner", "user", "admin", "root", "builder", "build", "ubuntu", "vagrant", "docker", "localhost", "administrator", "test", "dev", "default"}


def git(*a: str) -> str:
    return subprocess.run(["git", *a], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", check=True).stdout


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("rev", nargs="?", default="HEAD")
    ap.add_argument("--name", action="append", default=[])
    a = ap.parse_args()
    names = {n.strip() for n in a.name + os.environ.get("BLACKBOX_SCRUB_HINTS", "").split(",") + milestone.home_hints() if len(n.strip()) >= 3}
    plain = sorted(n for n in names if n.lower() not in COMMON)
    checks = dict(GENERIC)
    if plain:
        alt = "|".join(re.escape(n) for n in plain)
        checks["machine name"] = (alt, re.compile("(?i)" + alt))
    commits = git("rev-list", a.rev).split()
    found: dict[tuple[str, str, str], int] = {}
    for c in commits:
        meta = git("log", "-1", "--format=%an%n%ae%n%cn%n%ce%n%B", c)
        for label, (_, exact) in checks.items():
            if exact.search(meta):
                found[(c, "commit metadata or message", label)] = 1
        for label, (cheap, exact) in checks.items():
            g = subprocess.run(["git", "grep", "-I", "-n", "-i", "-E", "-e", cheap, c], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")
            for line in g.stdout.splitlines():
                parts = line.split(":", 3)          # <rev>:<path>:<line>:<text>
                if len(parts) == 4 and exact.search(parts[3]):
                    found[(c, parts[1], label)] = found.get((c, parts[1], label), 0) + 1
    print(f"scanned {len(commits)} commits reachable from {a.rev}; {len(plain)} machine name(s) searched (values not printed); {len(GENERIC)} generic path patterns")
    for (c, where, label), n in sorted(found.items()):
        print(f"  FINDING {c[:10]}  {label}: {where} ({n})")
    print("RESULT:", "no findings" if not found else f"{len(found)} findings")
    return 1 if found else 0


if __name__ == "__main__":
    raise SystemExit(main())
