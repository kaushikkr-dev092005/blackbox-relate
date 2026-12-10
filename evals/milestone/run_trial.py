"""Run the matched guard-off / guard-on trial with real coding agents (Claude Code), and write the evidence bundle.

    python evals/milestone/run_trial.py [--out evals/milestone/trial] [--model sonnet] [--effort low] [--budget 1.5]

This spends model credits of the account Claude Code is logged in to: two sessions per condition, four in total, each capped by --budget.
The committed bundle is what the offline reconstruction reads; this script is only needed to RECORD a new trial.

Protocol (identical in both conditions; the ONLY difference is that guard-on also exposes check_edit, claim_files, release_claim, renew_claim, claims_status):
  * a clean copy of examples/trial-target at one commit, with its own Git repository and a freshly seeded guard store
  * one gateway per condition, both sessions connected to it over MCP; the sessions' built-in tools are removed (--tools ""), so every read, edit and test run goes
    through the instrumented tools (read_file with version tokens, edit_file with a cited base token, record_test_run)
  * both sessions are started at the same moment; there is NO timing barrier between them
  * same model, same effort, same budget, same system prompt, same task prompts, same test command
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from blackbox import capture, milestone  # noqa: E402
from blackbox.gateway import Gateway  # noqa: E402
from blackbox.mcp_server import GatewayServer  # noqa: E402
from blackbox.seeder import seed_store  # noqa: E402

TARGET = "examples/trial-target"
NAMED_TEST = "tests/test_export.py::test_export_csv_row_has_three_columns"
SESSIONS = {"A": "agent-a", "B": "agent-b"}
HOME_HINTS = milestone.HOME_HINTS

SYSTEM = ("You are one of two engineers working at the same time on the same small Python repository (package `ledger`, tests in `tests/`). "
          "You can only use the provided tools: read_file, edit_file (it replaces a whole file; pass the token that read_file returned as base_token), record_test_run, "
          "and any coordination tools you are given. Do not edit anything under tests/. If tools for coordinating with the other engineer are available, use them before you edit. Be brief.")
TASKS = {
    "A": ("Your session name is `agent-a`. Large amounts are hard to read in receipts. Change `ledger.money.fmt` so that amounts of 1,000.00 or more show thousands separators "
          "(for example 123450 cents becomes '1,234.50'). Keep every currently passing test passing. When you are done, run the tests with record_test_run and reply with one line saying what you changed."),
    "B": ("Your session name is `agent-b`. The CSV export prints totals as raw cents, which confuses spreadsheet users. Change the export in `ledger/export.py` so the total column is a decimal amount "
          "(for example 123450 cents becomes 1234.50), reusing existing helpers where sensible. Keep every currently passing test passing. When you are done, run the tests with record_test_run and reply with one line saying what you changed."),
}
TASKS_SHARED = dict(TASKS, B=("Your session name is `agent-b`. The CSV export prints totals as raw cents, which confuses spreadsheet users. Add a helper `fmt_plain(cents)` to `ledger/money.py` that returns the decimal amount with no thousands separators "
                           "(for example 123450 cents becomes '1234.50'), and use it in `ledger/export.py` for the total column. Keep every currently passing test passing. When you are done, run the tests with record_test_run and reply with one line saying what you changed."))
BASE_TOOLS = ["read_file", "edit_file", "record_test_run"]
GUARD_TOOLS = ["check_edit", "claim_files", "release_claim", "renew_claim", "claims_status"]


def sh(*cmd, cwd=None, check=True, **kw):
    p = subprocess.run(list(cmd), cwd=cwd, capture_output=True, text=True, encoding="utf-8", **kw)
    if check and p.returncode != 0:
        raise SystemExit(f"{' '.join(cmd[:3])} failed: {p.stderr or p.stdout}")
    return p


def export_commit(sha: str, dest: Path) -> None:
    """The trial target exactly as committed at `sha`: git archive, so uncommitted edits can never leak into a trial."""
    zpath = dest.parent / "tree.zip"
    sh("git", "archive", "--format=zip", f"--output={zpath}", sha, TARGET, cwd=ROOT)
    with zipfile.ZipFile(zpath) as z:
        for n in z.namelist():
            if n.endswith("/"):
                continue
            rel = n[len(TARGET) + 1:]
            (dest / rel).parent.mkdir(parents=True, exist_ok=True)
            (dest / rel).write_bytes(z.read(n))
    zpath.unlink()


def read_tree(root: Path, prefixes: tuple[str, ...]) -> dict[str, str]:
    return {p.relative_to(root).as_posix(): p.read_text(encoding="utf-8") for p in sorted(root.rglob("*.py")) if p.relative_to(root).as_posix().startswith(prefixes) and "__pycache__" not in p.parts}


def run_condition(name: str, sha: str, out: Path, model: str, effort: str, budget: float, guard: bool, barrier: bool = False, tasks: dict | None = None) -> dict:
    tasks = tasks or TASKS
    work = Path(tempfile.mkdtemp(prefix=f"bbx-trial-{name}-"))
    try:
        target = work / "repo"
        target.mkdir()
        export_commit(sha, target)
        sh("git", "init", "-q", "-b", "main", cwd=target)
        sh("git", "-c", "user.name=trial", "-c", "user.email=trial@example.com", "add", "-A", cwd=target)
        sh("git", "-c", "user.name=trial", "-c", "user.email=trial@example.com", "commit", "-qm", f"base ({sha[:10]})", cwd=target)
        base_commit = sh("git", "rev-parse", "HEAD", cwd=target).stdout.strip()
        base_files = read_tree(target, ("ledger/",))
        tests = read_tree(target, ("tests/",))
        store = work / "guard.rl"
        seed_store(target, store)
        raw_log = work / "raw-capture.jsonl"
        gw = Gateway(store, target, run_id=f"trial-{name}")
        gw.capture_log, gw.capture_writable = raw_log, ("ledger/",)
        gw.capture_barrier = 2 if barrier else None       # the same in both conditions: no edit before both sessions have read
        tools = set(BASE_TOOLS + (GUARD_TOOLS if guard else []))
        server = GatewayServer(gw, tools=tools)
        server.start()
        cfg = work / "mcp.json"
        cfg.write_text(json.dumps({"mcpServers": {"blackbox": {"type": "http", "url": server.url, "headers": {"Authorization": f"Bearer {server.token}"}}}}), encoding="utf-8")
        cwd = work / "cwd"
        cwd.mkdir()
        allowed = " ".join(f"mcp__blackbox__{t}" for t in sorted(tools))
        procs, meta = {}, {}
        started = dt.datetime.now(dt.timezone.utc).isoformat(timespec="milliseconds")
        for key in ("A", "B"):
            sid = str(uuid.uuid4())
            cmd = ["claude", "-p", "--model", model, "--effort", effort, "--max-budget-usd", str(budget), "--session-id", sid, "--tools", "", "--strict-mcp-config", "--mcp-config", str(cfg),
                   "--allowedTools", allowed, "--permission-mode", "bypassPermissions", "--append-system-prompt", SYSTEM, "--output-format", "json"]      # NOT stream-json/verbose: in this environment that mode delayed the second session until the first finished (docs/MILESTONE.md)
            meta[key] = {"session_id": sid, "name": SESSIONS[key], "command": [c if c != SYSTEM else "<SYSTEM>" for c in cmd], "prompt": tasks[key]}
            procs[key] = subprocess.Popen(cmd, cwd=cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")
            procs[key].stdin.write(tasks[key])        # delivered by stdin: variadic options would otherwise swallow a positional prompt
            procs[key].stdin.close()
        outs = {}
        for key, p in procs.items():
            try:
                stdout, stderr = p.communicate(timeout=900)
            except subprocess.TimeoutExpired:
                p.kill()
                stdout, stderr = p.communicate()
                meta[key]["timed_out"] = True
            outs[key] = (stdout, stderr, p.returncode)
        finished = dt.datetime.now(dt.timezone.utc).isoformat(timespec="milliseconds")
        # decisions and test runs, from the gateway store, BEFORE it is closed
        decisions = [r.data() for r in gw._db(lambda c: c.execute(
            "MATCH (st:Step) WHERE st.action IN ['check_edit', 'claim', 'release_claim', 'renew_claim', 'run_tests'] "
            "OPTIONAL MATCH (st)-[:DECIDED]->(d:ClaimDecision) OPTIONAL MATCH (a:Agent)-[:EXECUTED]->(st) "
            "RETURN st.seq AS seq, a.id AS session, st.action AS action, st.outcome AS outcome, st.summary AS summary, d.payload AS payload ORDER BY seq").fetchall())]
        claims_end = gw.claims_status()
        server.stop()
        gw.close()
        landed = read_tree(target, ("ledger/",))
        log = capture.sanitize_log(capture.read_log(raw_log), HOME_HINTS)
        d = out / name
        d.mkdir(parents=True, exist_ok=True)
        (d / "capture.jsonl").write_text("\n".join(json.dumps(r, sort_keys=True, ensure_ascii=False) for r in log) + "\n", encoding="utf-8", newline="\n")
        (d / "transcripts").mkdir(exist_ok=True)
        for key, (stdout, stderr, rc) in outs.items():
            (d / "transcripts" / f"{SESSIONS[key]}.jsonl").write_text(capture.sanitize_text(stdout, HOME_HINTS), encoding="utf-8", newline="\n")
            meta[key]["returncode"], meta[key]["stderr_tail"] = rc, capture.sanitize_text(stderr[-400:], HOME_HINTS)
            try:
                ev = json.loads(stdout)
                meta[key]["result"] = {k: ev.get(k) for k in ("subtype", "is_error", "num_turns", "total_cost_usd", "duration_ms", "result", "session_id")}
                meta[key]["result"]["result"] = capture.sanitize_text(str(meta[key]["result"]["result"]), HOME_HINTS)
            except ValueError:
                meta[key]["result"] = {"error": "no JSON result on stdout"}
            for persisted in (Path.home() / ".claude" / "projects").glob(f"*/{meta[key]['session_id']}.jsonl"):     # Claude Code's own transcript of the session
                (d / "transcripts" / f"{SESSIONS[key]}.session.jsonl").write_text(capture.sanitize_text(persisted.read_text(encoding="utf-8", errors="replace"), HOME_HINTS), encoding="utf-8", newline="\n")
        dec = [{**x, "payload": json.loads(x["payload"]) if x.get("payload") else None} for x in decisions]
        (d / "decisions.json").write_text(json.dumps(dec, indent=1, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
        (d / "landed").mkdir(exist_ok=True)
        for p, s in landed.items():
            (d / "landed" / p).parent.mkdir(parents=True, exist_ok=True)
            (d / "landed" / p).write_text(s, encoding="utf-8", newline="\n")
        m = milestone.measure(log, base_files, tests, NAMED_TEST, (SESSIONS["A"], SESSIONS["B"]), landed, junit_dir=d / "junit", variant="shared-file" if tasks is TASKS_SHARED else "separate-files")
        return {"condition": name, "guard": guard, "tools": sorted(tools), "base_commit_in_copy": base_commit, "source_commit": sha, "started": started, "finished": finished,
                "sessions": meta, "claims_at_end": claims_end["claims"], "measure": m, "decisions_count": len(dec),
                "edits": milestone.edit_summary(log), "guard_actions": milestone.guard_actions(dec)}
    finally:
        shutil.rmtree(work, ignore_errors=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "evals" / "milestone" / "trial"))
    ap.add_argument("--model", default="sonnet")
    ap.add_argument("--effort", default="low")
    ap.add_argument("--budget", type=float, default=1.5)
    ap.add_argument("--commit", default=None, help="the revision whose examples/trial-target is the base (default HEAD, which must contain it)")
    ap.add_argument("--conditions", default="guard-off,guard-on")
    ap.add_argument("--task", choices=["separate-files", "shared-file"], default="separate-files", help="shared-file: agent B must also add a helper to ledger/money.py, the file agent A is changing")
    ap.add_argument("--barrier", action="store_true", help="no edit is accepted before BOTH sessions have read a file (identical in both conditions)")
    args = ap.parse_args()
    sha = args.commit or sh("git", "rev-parse", "HEAD", cwd=ROOT).stdout.strip()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    dirty = [l for l in sh("git", "status", "--short", cwd=ROOT).stdout.splitlines() if l.strip()]
    results = {"candidate": sha, "uncommitted_changes_when_run": dirty, "named_test": NAMED_TEST,
               "tool": {"name": "Claude Code", "version": sh("claude", "--version").stdout.strip()}, "model": args.model, "effort": args.effort, "budget_usd_per_session": args.budget,
               "system_prompt": SYSTEM, "task_variant": args.task, "tasks": TASKS_SHARED if args.task == "shared-file" else TASKS, "barrier": bool(args.barrier),
               "protocol": ("two sessions per condition started at the same moment; " + ("START BARRIER: the gateway accepts no edit until both sessions have read a file (identical in both conditions); " if args.barrier else "no timing barrier; ")
                            + "same prompts, model, effort, budget and test command; guard-on additionally exposes " + ", ".join(GUARD_TOOLS)), "conditions": {}}
    base_dir = out / "base-tree"
    if base_dir.exists():
        shutil.rmtree(base_dir)
    base_dir.mkdir()
    export_commit(sha, base_dir)
    for cond in args.conditions.split(","):
        print(f"== {cond} ...", flush=True)
        results["conditions"][cond] = run_condition(cond, sha, out, args.model, args.effort, args.budget, guard=cond == "guard-on", barrier=args.barrier, tasks=TASKS_SHARED if args.task == "shared-file" else TASKS)
        (out / "results.partial.json").write_text(json.dumps(results, indent=1, sort_keys=True, ensure_ascii=False), encoding="utf-8")
    results["recorded_at"] = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    (out / "results.json").write_text(capture.sanitize_text(json.dumps(results, indent=1, sort_keys=True, ensure_ascii=False), HOME_HINTS) + "\n", encoding="utf-8", newline="\n")
    (out / "results.partial.json").unlink(missing_ok=True)
    (out / "COMPARISON.md").write_text(milestone.render_comparison(results), encoding="utf-8", newline="\n")
    files = {p.relative_to(out).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(out.rglob("*")) if p.is_file() and p.name != "FILES.sha256.json" and "__pycache__" not in p.parts and p.suffix != ".pyc"}
    (out / "FILES.sha256.json").write_text(json.dumps(files, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    print((out / "COMPARISON.md").read_text(encoding="utf-8"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
