"""`python -m blackbox <command>`. Commands are added milestone by milestone."""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def cmd_seed(args) -> int:
    from blackbox.seeder import seed_store
    from blackbox.store import StoreLocked

    store = Path(args.store)
    if args.force and store.exists():
        shutil.rmtree(store) if store.is_dir() else store.unlink()
    try:
        summary = seed_store(args.target, store)
    except StoreLocked as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 5
    print(json.dumps(summary, indent=2))
    print(f"seeded {store}")
    return 0


def cmd_doctor(args) -> int:
    import relate

    ok = True
    exe = shutil.which("relate")
    if exe:
        ver = subprocess.run([exe, "--version"], capture_output=True, text=True).stdout.splitlines()[0]
        print(f"relate CLI : {ver} ({exe})")
    else:
        ok = False
        print("relate CLI : NOT FOUND on PATH. Install it (see README); on Windows open a new terminal after installing.")
    print(f"relate-db  : {getattr(relate, '__version__', 'installed')} (Python package)")
    print(f"python     : {sys.version.split()[0]}")
    if args.store:
        from blackbox.store import StoreLocked, open_store
        try:
            open_store(args.store, read_only=True).close()
            print(f"store      : {args.store} opens read-only (not locked)")
        except StoreLocked as exc:
            ok = False
            print(f"store      : LOCKED. {exc}")
        except Exception as exc:  # noqa: BLE001
            ok = False
            print(f"store      : cannot open {args.store}: {exc}")
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="blackbox", description="Blackbox.relate")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("seed", help="build the seq-0 code graph for the demo target")
    p.add_argument("--target", default=str(REPO_ROOT / "demo-target"))
    p.add_argument("--store", default=str(REPO_ROOT / "runs" / "seed.rl"))
    p.add_argument("--force", action="store_true", help="delete an existing store first")
    p.set_defaults(fn=cmd_seed)

    p = sub.add_parser("doctor", help="check the Relate install and whether a store is locked")
    p.add_argument("--store", default=None)
    p.set_defaults(fn=cmd_doctor)

    args = parser.parse_args(argv)
    return args.fn(args)
