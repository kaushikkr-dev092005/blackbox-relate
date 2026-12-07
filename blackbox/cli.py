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


def cmd_serve(args) -> int:
    from blackbox.gateway import Gateway, ToolError
    from blackbox.store import StoreLocked

    try:
        gw = Gateway(args.store, args.target)
    except StoreLocked as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 5
    except ToolError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    if args.stdio:
        from blackbox.mcp_server import build_mcp
        try:
            build_mcp(gw).run(transport="stdio")
        finally:
            gw.close()
        return 0
    from blackbox.mcp_server import GatewayServer
    server = GatewayServer(gw, host=args.host, port=args.port, token=args.token)
    print(f"gateway listening: {server.url}", flush=True)
    print(f"bearer token     : {server.token}", flush=True)
    print("agents connect with: Authorization: Bearer <token>   (Ctrl-C to stop)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        gw.close()
    return 0


def cmd_demo(args) -> int:
    from blackbox.demo import run_demo

    return run_demo(Path(args.target), Path(args.pristine), Path(args.live), Path(args.out))


def cmd_replay(args) -> int:
    from blackbox.replay import print_timeline
    from blackbox.store import StoreLocked

    try:
        return print_timeline(args.store, up_to=args.until)
    except StoreLocked as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 5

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

    p = sub.add_parser("serve", help="start the gateway (the single writer) on a seeded store")
    p.add_argument("--store", default=str(REPO_ROOT / "runs" / "live"))
    p.add_argument("--target", default=str(REPO_ROOT / "runs" / "work" / "demo-target"))
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=0, help="0 picks a free port")
    p.add_argument("--token", default=None, help="bearer token (generated if omitted)")
    p.add_argument("--stdio", action="store_true", help="serve one external agent over stdio instead of HTTP")
    p.set_defaults(fn=cmd_serve)

    p = sub.add_parser("demo", help="run the three-agent demo end to end and write stores/demo-flight.rl")
    p.add_argument("--target", default=str(REPO_ROOT / "runs" / "work" / "demo-target"), help="working copy the agents edit")
    p.add_argument("--pristine", default=str(REPO_ROOT / "demo-target"))
    p.add_argument("--live", default=str(REPO_ROOT / "runs" / "live"))
    p.add_argument("--out", default=str(REPO_ROOT / "stores" / "demo-flight.rl"))
    p.set_defaults(fn=cmd_demo)

    p = sub.add_parser("replay", help="print the recorded timeline of a store (no processes, no keys)")
    p.add_argument("--store", default=str(REPO_ROOT / "stores" / "demo-flight.rl"))
    p.add_argument("--until", type=int, default=None, help="show only steps with seq <= N")
    p.set_defaults(fn=cmd_replay)

    p = sub.add_parser("doctor", help="check the Relate install and whether a store is locked")
    p.add_argument("--store", default=None)
    p.set_defaults(fn=cmd_doctor)

    args = parser.parse_args(argv)
    return args.fn(args)
