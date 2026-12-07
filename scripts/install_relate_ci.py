"""Install a pinned `relate` CLI for CI, on Linux, macOS or Windows, failing closed on any check.

This follows Relate's documented pinned-install steps (https://relatedb.ai/docs/guides/agents/use-in-ci/):
  1. the SSH signature on SHA256SUMS verifies against the pinned release signing key,
  2. the signed first line names exactly the requested release,
  3. the binary's SHA-256 matches its line in SHA256SUMS.

Usage: python scripts/install_relate_ci.py [--version 1.5.0] [--dest DIR]
Prints the install directory on the last line. Needs `ssh-keygen` (OpenSSH), present on GitHub's runners.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

SIGNER = "relate-release"
SIGNING_KEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIHgv/GHY5mtv/HopH/J/T7KrTT7eOVFEG2ueT4iRKwbK"
BASE = "https://github.com/relatedb/relate/releases/download/v{version}/{name}"


def asset_name() -> tuple[str, str]:
    system, machine = platform.system(), platform.machine().lower()
    arm = machine in ("arm64", "aarch64")
    if system == "Linux":
        return ("relate-linux-arm64" if arm else "relate-linux-amd64"), "relate"
    if system == "Darwin":
        return ("relate-darwin-arm64" if arm else "relate-darwin-amd64"), "relate"
    if system == "Windows":
        return "relate-windows-amd64.exe", "relate.exe"
    raise SystemExit(f"unsupported platform {system}/{machine}")


def fetch(version: str, name: str, dest: Path) -> Path:
    path = dest / name
    with urllib.request.urlopen(BASE.format(version=version, name=name), timeout=120) as resp, open(path, "wb") as fh:
        shutil.copyfileobj(resp, fh)
    return path


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--version", default="1.5.0")
    ap.add_argument("--dest", default=str(Path.home() / ".local" / "bin"))
    args = ap.parse_args()
    asset, final = asset_name()
    if shutil.which("ssh-keygen") is None:
        raise SystemExit("ssh-keygen (OpenSSH) is required to verify the release signature")
    with tempfile.TemporaryDirectory(prefix="relate-dl-") as tmp:
        tmp_path = Path(tmp)
        binary = fetch(args.version, asset, tmp_path)
        sums = fetch(args.version, "SHA256SUMS", tmp_path)
        sig = fetch(args.version, "SHA256SUMS.sig", tmp_path)
        (tmp_path / "allowed_signers").write_text(f"{SIGNER} {SIGNING_KEY} {SIGNER}\n", encoding="utf-8")
        with open(sums, "rb") as stdin:
            proc = subprocess.run(["ssh-keygen", "-Y", "verify", "-f", str(tmp_path / "allowed_signers"), "-I", SIGNER,
                                   "-n", SIGNER, "-s", str(sig)], stdin=stdin, capture_output=True, text=True)
        if proc.returncode != 0:
            raise SystemExit(f"SIGNATURE CHECK FAILED:\n{proc.stdout}{proc.stderr}")
        print("signature:", proc.stdout.strip() or "ok")
        lines = sums.read_text(encoding="utf-8").splitlines()
        want = f"# {SIGNER}-version: v{args.version}"
        if not lines or lines[0] != want:
            raise SystemExit(f"VERSION HEADER MISMATCH: expected {want!r}, got {lines[:1]!r}")
        entry = [ln.split() for ln in lines if ln.strip().endswith(" " + asset) or ln.split()[-1:] == [asset]]
        if len(entry) != 1:
            raise SystemExit(f"{asset} not listed exactly once in SHA256SUMS")
        digest = hashlib.sha256(binary.read_bytes()).hexdigest()
        if digest != entry[0][0].lower():
            raise SystemExit(f"CHECKSUM MISMATCH for {asset}: {digest} != {entry[0][0]}")
        print(f"checksum: {asset} sha256 {digest} ok")
        dest = Path(args.dest)
        dest.mkdir(parents=True, exist_ok=True)
        target = dest / final
        shutil.copyfile(binary, target)
        target.chmod(0o755)
    out = subprocess.run([str(target), "--version"], capture_output=True, text=True, env={"DO_NOT_TRACK": "1", "PATH": ""})
    print(out.stdout.splitlines()[0] if out.stdout else out.stderr)
    if f"v{args.version}" not in out.stdout:
        raise SystemExit(f"installed binary reports {out.stdout!r}, expected v{args.version}")
    print(dest)
    github_path = os.environ.get("GITHUB_PATH")
    if github_path:  # make `relate` available to the following steps of a GitHub Actions job
        with open(github_path, "a", encoding="utf-8") as fh:
            fh.write(str(dest) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
