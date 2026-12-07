"""Print SHA-256 hashes of every file under viewer/vendor (excluding VENDOR.md) in VENDOR.md's format."""
from __future__ import annotations

import hashlib
from pathlib import Path

VENDOR = Path(__file__).resolve().parents[1] / "viewer" / "vendor"


def hashes() -> dict[str, str]:
    out = {}
    for path in sorted(VENDOR.rglob("*")):
        if path.is_file() and path.name != "VENDOR.md":
            out[path.relative_to(VENDOR).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    return out


if __name__ == "__main__":
    for rel, digest in sorted(hashes().items(), key=lambda kv: (kv[0].split("/")[0], kv[0])):
        print(f"{digest}  {rel}")