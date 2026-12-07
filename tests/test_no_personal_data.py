"""The recording and every tracked text file must be free of local paths, home directories and e-mail addresses."""
import re
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
PATTERNS = {
    "windows user path": re.compile(r"[A-Za-z]:[\\/]+Users[\\/]", re.I),
    "unix home path": re.compile(r"(?<![\w.])/(?:home|Users)/[A-Za-z0-9_.-]+/"),
    "windows profile path": re.compile(r"[A-Za-z]:[\\/]+Documents and Settings[\\/]", re.I),
    "e-mail address": re.compile(r"[A-Za-z0-9._%+-]+@(?!example\.(?:com|org|net)\b)[A-Za-z0-9.-]+\.[A-Za-z]{2,}", re.I),
}
# Third-party files and the one noreply identity used for commits are out of scope.
SKIP_PREFIXES = ("viewer/vendor/",)


def tracked_text_files():
    # tracked files AND new files that are not git-ignored, so a file is scanned before it is ever committed
    out = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard"], cwd=REPO,
                         capture_output=True, text=True, check=True).stdout.split("\n")
    for rel in filter(None, out):
        if rel.startswith(SKIP_PREFIXES) or rel.endswith((".rl", ".png", ".gif", ".wasm", ".ico")):
            continue
        path = REPO / rel
        try:
            yield rel, path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, FileNotFoundError):
            continue


def test_no_local_paths_or_emails_in_tracked_files_or_the_recording():
    hits = []
    for rel, text in tracked_text_files():
        for name, rx in PATTERNS.items():
            for m in rx.finditer(text):
                hits.append(f"{rel}: {name}: {m.group(0)!r}")
    assert not hits, "\n".join(hits[:20])


def test_the_binary_recording_has_no_local_paths_either():
    blob = (REPO / "stores" / "demo-flight.rl").read_bytes().decode("latin-1")
    for name, rx in PATTERNS.items():
        assert not rx.search(blob), name
