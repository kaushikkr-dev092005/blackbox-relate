"""`python -m blackbox demo`: reset the target, seed, start the gateway, run three agent processes, finalize."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

from blackbox import relatecli
from blackbox.gateway import Gateway
from blackbox.mcp_server import GatewayServer
from blackbox.seeder import seed_store

REPO = Path(__file__).resolve().parents[1]
from blackbox.agents.registry import ROLES  # start order; all run concurrently as separate processes
COLOURS = {"investigator": "36", "patcher": "33", "verifier": "32"}
DEFAULT_COLOUR = "37"


def _use_colour() -> bool:
    if os.environ.get("NO_COLOR") or not sys.stdout.isatty():
        return False
    if os.name == "nt":
        os.system("")  # enables ANSI escape processing in the Windows console
    return True


def reset_target(target: Path, pristine: Path) -> None:
    if target.exists():
        shutil.rmtree(target)
    shutil.copytree(pristine, target, ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"))


def _pump(role: str, stream, colour: bool, lock: threading.Lock) -> None:
    for raw in iter(stream.readline, ""):
        line = raw.rstrip("\n")
        if not line:
            continue
        with lock:
            if colour:
                c = COLOURS.get(role, DEFAULT_COLOUR)
                red = "REJECTED" in line
                print(f"\x1b[{'1;31' if red else c}m{line}\x1b[0m", flush=True)
            else:
                print(line, flush=True)


def run_demo(target: Path, pristine: Path, live: Path, out: Path, timeout: float = 240.0) -> int:
    if not relatecli.find_relate():
        print(relatecli.INSTALL_HELP, file=sys.stderr)
        return 2
    colour = _use_colour()
    print(f"== reset {target.name} from {pristine.name}")
    reset_target(target, pristine)
    if live.exists():
        shutil.rmtree(live)
    print("== seed code graph (AST + per-test coverage) into the live directory store", flush=True)
    summary = seed_store(target, live)
    print(f"   {summary['symbols']} symbols, {summary['calls']} calls, {summary['tests']} tests, "
          f"{summary['covers']} coverage links, {summary['failing_at_seed']} tests failing")

    gw = Gateway(live, target)
    server = GatewayServer(gw)
    server.start()
    print(f"== gateway: the only process that writes {live.name}/ ; MCP at {server.url} (bearer token)")
    print("== three agent processes start now (interleaved by seq)\n", flush=True)

    env = dict(os.environ, BLACKBOX_URL=server.url, BLACKBOX_TOKEN=server.token, PYTHONUNBUFFERED="1",
               PYTHONDONTWRITEBYTECODE="1",
               PYTHONPATH=os.pathsep.join([str(REPO), os.environ.get("PYTHONPATH", "")]).rstrip(os.pathsep))
    procs: dict[str, subprocess.Popen] = {}
    out_lock = threading.Lock()
    pumps = []
    for role in ROLES:
        p = subprocess.Popen([sys.executable, "-m", f"blackbox.agents.{role}"], env=env, text=True,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, cwd=REPO)
        procs[role] = p
        t = threading.Thread(target=_pump, args=(role, p.stdout, colour, out_lock), daemon=True)
        t.start()
        pumps.append(t)
    deadline = time.time() + timeout
    codes: dict[str, int] = {}
    for role, p in procs.items():
        try:
            codes[role] = p.wait(timeout=max(1.0, deadline - time.time()))
        except subprocess.TimeoutExpired:
            p.kill()
            codes[role] = -9
    for t in pumps:
        t.join(timeout=5)
    server.stop()
    gw.close()
    print()
    bad = {r: c for r, c in codes.items() if c != 0}
    if bad:
        print(f"== agents failed: {bad}", file=sys.stderr)
        return 1

    print(f"== finalize: relate clone {live.name}/ -> {out}")
    relatecli.clone(live, out)
    try:
        from blackbox.export import export_graph_json
        gj = out.with_suffix(".graph.json")
        export_graph_json(out, gj)
        print(f"== exported {gj}")
    except ImportError:
        pass
    try:
        from blackbox.verify import run_verify
        print("== verify")
        return run_verify(out)
    except ImportError:
        return 0