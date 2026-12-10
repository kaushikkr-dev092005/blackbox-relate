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


def cmd_timeline(args) -> int:
    from blackbox.timeline import print_timeline
    from blackbox.store import StoreLocked

    try:
        return print_timeline(args.store, up_to=args.until)
    except StoreLocked as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 5

def cmd_export(args) -> int:
    from blackbox.export import export_graph_json
    from blackbox.store import StoreLocked

    out = Path(args.out) if args.out else Path(args.store).with_suffix(".graph.json")
    try:
        doc = export_graph_json(args.store, out)
    except StoreLocked as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 5
    c = doc["counts"]
    print(f"wrote {out} ({c['nodes']} nodes, {c['relationships']} relationships, checksum {doc['checksum'][:12]}...)")
    return 0


def cmd_verify(args) -> int:
    """Guard recordings (Step nodes): the 12 recording checks. Trace stores (Event nodes): the hash chain of every run."""
    from blackbox.store import StoreLocked, open_store

    try:
        conn = open_store(args.store, read_only=True)
    except StoreLocked as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 5
    try:
        is_trace = conn.execute("MATCH (e:Event) RETURN count(e) AS n").single()["n"] > 0
        is_guard = conn.execute("MATCH (s:Step) RETURN count(s) AS n").single()["n"] > 0
        if is_trace or ((args.pin or args.run) and not is_guard):
            from blackbox.trace import verify as tv

            try:
                pins = tv.load_pins(args.pin) if args.pin else None
            except (OSError, ValueError) as exc:
                print(f"error reading pins: {exc}", file=sys.stderr)
                return 2
            reports = tv.verify_store(conn, args.run or None, pins)
            if not reports:
                print("error: no trace runs to verify", file=sys.stderr)
                return 1
            print(tv.render(reports))
            if args.pin:
                print(f"pinned head hashes from {Path(args.pin).name}: " + ("all match" if all(r.ok for r in reports) else "MISMATCH"))
            return 0 if all(r.ok for r in reports) else 1
        if is_guard and (args.pin or args.run):
            print("error: --pin and --run require a trace store", file=sys.stderr)
            return 2
        if not is_guard:
            print(f"error: {args.store} contains neither a guard recording nor a trace", file=sys.stderr)
            return 2
    finally:
        conn.close()
    from blackbox.verify import run_verify

    return run_verify(args.store)


def _table(rows: list[dict], width: int = 60) -> str:
    if not rows:
        return "(no rows)"
    cols = list(rows[0])
    cells = [[_cell(r.get(c), width) for c in cols] for r in rows]
    w = [max(len(c), *(len(row[i]) for row in cells)) for i, c in enumerate(cols)]
    line = lambda vals: "  ".join(v.ljust(w[i]) for i, v in enumerate(vals))  # noqa: E731
    return "\n".join([line(cols), line(["-" * x for x in w])] + [line(r) for r in cells])


def _cell(value, width: int) -> str:
    text = json.dumps(value, default=str) if isinstance(value, (list, dict)) else str(value)
    return text if len(text) <= width else text[:width - 3] + "..."


def cmd_query(args) -> int:
    from blackbox import queries
    from blackbox.store import StoreLocked, open_store

    if args.list:
        for key, p in queries.PRESETS.items():
            print(f"{key:<4} {p['title']}\n     {p['about']}")
        return 0
    overrides = {}
    for item in args.param or []:
        k, _, v = item.partition("=")
        overrides[k] = json.loads(v) if v[:1] in '[{"0123456789-tfn' else v
    try:
        conn = open_store(args.store, read_only=True)
    except StoreLocked as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 5
    try:
        if args.name in queries.PRESETS:
            params = queries.fill_params(conn, args.name, overrides)
            statement = queries.PRESETS[args.name]["cypher"]
        else:
            params, statement = overrides, args.name
        if args.show:
            print(statement + "\n")
        rows = [r.data() for r in conn.execute(statement, params).fetchall()]
    finally:
        conn.close()
    print(json.dumps(rows, indent=2, default=str) if args.json else _table(rows))
    return 0

def cmd_viewer(args) -> int:
    from blackbox.viewer_server import serve

    return serve(args.port, args.open)


def cmd_doctor(args) -> int:
    import relate

    ok = True
    exe = shutil.which("relate")
    if exe:
        ver = subprocess.run([exe, "--version"], capture_output=True, text=True).stdout.splitlines()[0]
        home = str(Path.home())
        shown = ("~" + exe[len(home):]) if exe.lower().startswith(home.lower()) else exe  # keep shared output free of usernames
        print(f"relate CLI : {ver} ({shown})")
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


def cmd_claims(args) -> int:
    """Pre-edit coordination from the shell. Opens the store as its writer, so stop a running `serve` first (or use the MCP tools)."""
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
    try:
        if args.action == "check":
            r = gw.check_edit(args.session, args.path)
            print(json.dumps(r, indent=2) if args.json else r["explanation"])
            return {"allow": 0, "advise": 0, "hold": 3, "insufficient": 4}[r["decision"]]
        if args.action == "claim":
            r = gw.claim_files(args.session, args.paths, args.request_id, args.ttl)
            print(json.dumps(r, indent=2))
            return 0 if r["granted"] else 3
        if args.action == "release":
            r = gw.release_claim(args.session, args.paths[0], args.token or "", args.reason)
            print(json.dumps(r, indent=2))
            return 0 if r["released"] else 3
        print(json.dumps(gw.claims_status(args.at), indent=2))
        return 0
    except ToolError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    finally:
        gw.close()


def cmd_capture(args) -> int:
    from blackbox import capture, capture_bundle
    from blackbox.store import StoreLocked

    try:
        if args.action == "verify":
            problems = capture_bundle.verify_files(Path(args.bundle))
            print("bundle intact" if not problems else "BUNDLE DOES NOT VERIFY:\n  " + "\n  ".join(problems))
            return 0 if not problems else 1
        if args.action == "reconstruct":
            r = capture_bundle.reconstruct(Path(args.bundle), Path(args.store), args.run)
            if args.json:
                print(json.dumps(r, indent=2))
                return 3 if r["clobbered"] else 0
            m = json.loads((Path(args.bundle) / "MANIFEST.json").read_text(encoding="utf-8"))
            print(f"RECONSTRUCT  {args.bundle}  ({m['kind']}; {m['tool'].get('name')} {m['tool'].get('version')})")
            print(f"  {r['events']} events {'imported' if r['imported'] else 'already in the store (no duplicates)'}; chain head {r['head_hash'][:16]}...")
            for a in r["assessments"]:
                why = f" ({'; '.join(a['reasons'])})" if a["reasons"] else ""
                print(f"  edit #{a['write_seq']} {a['writer']} on {a['path']}: read {a['freshness']}, effect {a['effect'] or '-'}, end state {a['end_state'] or '-'} => {a['verdict']}{why}")
            c = r["coverage"]
            print(f"  assessed {c['assessed']} of {c['writes']} edits; {c['unassessable']} could not be assessed (not the same as clean)")
            return 3 if r["clobbered"] else 0
    except (ValueError, OSError, capture.CaptureError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except StoreLocked as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 5
    return 2


def cmd_impact(args) -> int:
    from blackbox import history, impact
    from blackbox.store import open_store

    conn = hist = None
    if args.store and Path(args.store).exists() and not args.no_coverage:
        conn = open_store(args.store, read_only=True)
    try:
        if args.repo:
            hist = open_store(args.history_store or ":memory:")
            top = args.subdir or ""
            history.ingest(hist, Path(args.repo), args.rev, top)
        index = impact.Index(Path(args.target), args.package, conn, hist)
        r = index.impact(args.query, args.max_hops, args.text, args.pick, use_coverage=not args.no_coverage, reviewers=args.reviewers)
    except (RuntimeError, OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    finally:
        for c in (conn, hist):
            if c is not None:
                c.close()
    print(json.dumps(r, indent=2) if args.json else impact.render(r))
    return 0 if r["symbols"] else 3


def cmd_eval(args) -> int:
    from blackbox.evals import runner
    return runner.main(args.name, Path(args.out) if args.out else None, args.smoke, args)


def cmd_bundle(args) -> int:
    from blackbox import bundle, review

    try:
        if args.action == "incident":
            m = bundle.build(Path(args.out or "incident-bundle"))
            print(f"wrote {args.out or 'incident-bundle'}: {len(m['runs'])} runs, {len(m['scoped_versions'])} scoped file versions; verify with: python -m blackbox bundle verify {args.out or 'incident-bundle'}")
            return 0
        if args.action == "verify":
            problems = bundle.check(Path(args.out))
            print("bundle verifies: store chains match the pins, snapshots and test outcomes match the store, every file hash matches" if not problems
                  else "BUNDLE DOES NOT VERIFY:\n  " + "\n  ".join(problems))
            return 0 if not problems else 1
        if args.action == "report":
            r = review.write_report(Path(args.out or "incident-report.md"), github_summary=args.github_summary)
            print(f"wrote {r['written']}" + (" and appended it to the GitHub job summary" if r["github_summary_appended"] else ""))
            return 0
    except (ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 2


def cmd_milestone(args) -> int:
    """Offline reconstruction of the real-agent coordination milestone: no model, no key, no network."""
    import subprocess
    from blackbox import milestone

    root = REPO_ROOT / "evals" / "milestone"
    code = 0
    summary: dict[str, dict] = {}
    if args.action in ("check-store", "all"):
        import tempfile
        out_json = args.store_out or str(Path(tempfile.gettempdir()) / "bbx-store-check.json")      # the committed evidence/store-check.json is left alone
        code |= subprocess.run([sys.executable, str(root / "check_store.py"), "--out", out_json], cwd=REPO_ROOT).returncode
    if args.action in ("reconstruct", "all"):
        bundles = [Path(b) for b in (args.bundles or [str(root / n) for n in ("trial", "trial-barrier", "trial-barrier-overlap", "trial-shared-file", "live-trial-ab99723")])]
        for b in bundles:
            if not (b / "results.json").exists():
                print(f"{b}: no results.json (skipped)")
                continue
            try:
                res = milestone.reconstruct(b)
            except (ValueError, OSError) as exc:
                print(f"error: {b}: {exc}", file=sys.stderr)
                code |= 2
                continue
            recorded = json.loads((b / "results.json").read_text(encoding="utf-8"))
            print(f"RECONSTRUCT {b.name}  candidate {recorded['candidate'][:12]}  ({recorded['tool']['name']} {recorded['tool']['version']}, model {recorded['model']}, barrier {recorded.get('barrier', False)})")
            for name, r in res.items():
                print(f"  {name:<10} named test {r['named_results']}  -> {r['named_outcome']}; landed tree: {r['landed_named']}; holds: {r['holds'] and r['holds']['count']}; matches the recorded result: {r['matches_recorded']}")
                code |= 0 if r["matches_recorded"] else 1
            summary[b.name] = {"recorded": recorded, "timeline": {n: r["timeline"] for n, r in res.items()}, "intent": {n: r["intent"] for n, r in res.items()}}
        if summary:
            table = milestone.render_summary(summary)
            print(table)
            if args.action == "all":
                (root / "COMPARISON.md").write_text(table, encoding="utf-8", newline="\n")
    return code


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

    p = sub.add_parser("timeline", help="print the recorded timeline of a guard recording (no processes, no keys)")
    p.add_argument("--store", default=str(REPO_ROOT / "stores" / "demo-flight.rl"))
    p.add_argument("--until", type=int, default=None, help="show only steps with seq <= N")
    p.set_defaults(fn=cmd_timeline)

    p = sub.add_parser("claims", help="pre-edit coordination: check, claim, release, status (exit 3 = hold, 4 = insufficient evidence)")
    p.add_argument("action", choices=["check", "claim", "release", "status"])
    p.add_argument("--store", default=str(REPO_ROOT / "runs" / "live"))
    p.add_argument("--target", default=str(REPO_ROOT / "runs" / "work" / "demo-target"))
    p.add_argument("--session", default="agent")
    p.add_argument("--path", default=None, help="check: the file about to be edited")
    p.add_argument("--paths", nargs="+", default=[], help="claim/release: repository-relative files")
    p.add_argument("--request-id", default=None)
    p.add_argument("--ttl", type=float, default=300.0)
    p.add_argument("--token", default=None)
    p.add_argument("--reason", default="released")
    p.add_argument("--at", type=int, default=None, help="status: rewind to the claims active after this step")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_claims)

    p = sub.add_parser("capture", help="verify or reconstruct a capture bundle (no model, no key, no network)")
    p.add_argument("action", choices=["verify", "reconstruct"])
    p.add_argument("bundle")
    p.add_argument("--store", default=str(REPO_ROOT / "runs" / "capture.rl"))
    p.add_argument("--run", default="capture")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_capture)

    p = sub.add_parser("impact", help="impact of changing a Python symbol or file: callers, public APIs, ranked tests with reasons, history-only co-change (exit 3 = nothing resolved)")
    p.add_argument("query", help="a qualified symbol (ledger.money.round_money), a path (ledger/money.py) or, with --text, wording")
    p.add_argument("--target", default=str(REPO_ROOT / "demo-target"))
    p.add_argument("--package", default="ledger")
    p.add_argument("--store", default=None, help="a seeded store with measured coverage (COVERS edges); optional")
    p.add_argument("--repo", default=None, help="a Git repository to index for co-change, history window and reviewers")
    p.add_argument("--subdir", default="", help="limit the history to this folder of the repository")
    p.add_argument("--rev", default="HEAD")
    p.add_argument("--history-store", default=None, help="keep the incremental history index here (default: in memory)")
    p.add_argument("--max-hops", type=int, default=6)
    p.add_argument("--text", action="store_true")
    p.add_argument("--pick", type=int, default=None, help="with --text: traverse the Nth candidate")
    p.add_argument("--no-coverage", action="store_true", help="ignore measured coverage (static references only)")
    p.add_argument("--reviewers", action="store_true", help="also suggest reviewers from local Git history, scoped to the affected files")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_impact)

    p = sub.add_parser("eval", help="run one evaluation: attribution | coordination | retrieval (one command each; --smoke is the small offline tier)")
    p.add_argument("name", choices=["attribution", "coordination", "retrieval"])
    p.add_argument("--smoke", action="store_true", help="the small offline tier that CI runs")
    p.add_argument("--out", default=None, help="where to write raw per-case results and the table (default: evals/<name>/results or evals/<name>/smoke)")
    p.add_argument("--workdir", default=None, help="coordination/retrieval full runs: where to clone the pinned repositories (default: a temp folder)")
    p.add_argument("--repos", nargs="*", default=None, help="coordination: restrict the full run to these repositories")
    p.set_defaults(fn=cmd_eval)

    p = sub.add_parser("bundle", help="portable incident evidence: `incident` writes a read-only bundle, `verify` checks one, `report` writes the reviewer report locally")
    p.add_argument("action", choices=["incident", "verify", "report"])
    p.add_argument("out", nargs="?", default=None, help="incident: output folder; verify: the bundle folder; report: the markdown file")
    p.add_argument("--github-summary", action="store_true", help="report: ALSO append to $GITHUB_STEP_SUMMARY (opt-in; does nothing outside GitHub Actions)")
    p.set_defaults(fn=cmd_bundle)

    p = sub.add_parser("milestone", help="reconstruct the real-agent coordination milestone results offline: check-store, reconstruct, or all")
    p.add_argument("action", choices=["check-store", "reconstruct", "all"])
    p.add_argument("bundles", nargs="*", help="reconstruct: trial folders (default: evals/milestone/trial and trial-barrier)")
    p.add_argument("--store-out", default=None)
    p.set_defaults(fn=cmd_milestone)

    p = sub.add_parser("export", help="write a *.graph.json (the viewer's input) from a store")
    p.add_argument("--store", default=str(REPO_ROOT / "stores" / "demo-flight.rl"))
    p.add_argument("--out", default=None, help="default: next to the store, *.graph.json")
    p.set_defaults(fn=cmd_export)

    p = sub.add_parser("verify", help="verify a store: the guard recording's checks, or a trace store's hash chains; non-zero exit on failure")
    p.add_argument("--store", default=str(REPO_ROOT / "stores" / "demo-flight.rl"))
    p.add_argument("--run", action="append", help="(trace store) only this run; repeatable")
    p.add_argument("--pin", default=None, help="(trace store) JSON file of {run: expected head hash}; a mismatch means the chain was rewritten")
    p.set_defaults(fn=cmd_verify)

    p = sub.add_parser("query", help="run a preset (Q1..Q5) or a read-only Cypher statement on a store")
    p.add_argument("name", nargs="?", default="Q2", help="Q1, Q2, Q3, Q4, Q4t, Q5, or a Cypher statement")
    p.add_argument("--store", default=str(REPO_ROOT / "stores" / "demo-flight.rl"))
    p.add_argument("--param", action="append", metavar="NAME=VALUE", help="override a parameter (JSON value)")
    p.add_argument("--show", action="store_true", help="print the Cypher before the result")
    p.add_argument("--json", action="store_true")
    p.add_argument("--list", action="store_true", help="list the presets")
    p.set_defaults(fn=cmd_query)

    p = sub.add_parser("viewer", help="serve the static viewer with correct MIME types (python -m http.server also works)")
    p.add_argument("--port", type=int, default=8000)
    p.add_argument("--open", action="store_true", help="open the browser")
    p.set_defaults(fn=cmd_viewer)

    p = sub.add_parser("doctor", help="check the Relate install and whether a store is locked")
    p.add_argument("--store", default=None)
    p.set_defaults(fn=cmd_doctor)

    from blackbox.trace import cli as trace_cli

    trace_cli.add_arguments(sub)

    args = parser.parse_args(argv)
    return args.fn(args)
