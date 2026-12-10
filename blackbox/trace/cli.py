"""CLI for the causal trace subsystem. Registered onto `python -m blackbox` by blackbox/cli.py."""
from __future__ import annotations

import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
DEFAULT_STORE = str(REPO / "stores" / "trace.rl")


def add_arguments(sub) -> None:
    p = sub.add_parser("record", help="record a scripted scenario or import an ordered file-edit trace")
    source = p.add_mutually_exclusive_group(required=True)
    source.add_argument("--scenario", choices=["planted", "control"])
    source.add_argument("--events", type=Path, help="import an ordered blackbox-edits/1 JSON trace")
    p.add_argument("--run", default=None, help="run id (default: the scenario name)")
    p.add_argument("--store", help="output store (default: runs/import.rl for imported events, stores/trace.rl for scenarios)")
    p.set_defaults(fn=cmd_record)

    p = sub.add_parser("edit-bases", help="did an imported edit use an outdated read?")
    p.add_argument("run")
    p.add_argument("--store", default="runs/import.rl")
    p.set_defaults(fn=cmd_edit_bases)

    p = sub.add_parser("runs", help="list the runs in a trace store")
    p.add_argument("--store", default=DEFAULT_STORE)
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_runs)

    p = sub.add_parser("blame", help="causal path, ancestor cone, blast radius and ranked root-cause CANDIDATES for an event, test, file or commit")
    p.add_argument("run")
    p.add_argument("target", nargs="?", default="commit",
                   help="event seq/id, `commit`, `step:<id>`, `test:<nodeid>`, or `file:<path>[:line]` (default: the final commit)")
    p.add_argument("--store", default=DEFAULT_STORE)
    p.add_argument("--top", type=int, default=5)
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_blame)

    p = sub.add_parser("hazards", help="assess every edit (read freshness, effect at the write, end state), and detect lost updates, doom loops and hallucinated APIs, and record them in the store")
    p.add_argument("run")
    p.add_argument("--store", default=DEFAULT_STORE)
    p.add_argument("--no-write", action="store_true", help="report only; do not materialise STALE_READ / CLOBBERED / Loop in the store")
    p.add_argument("--min-loop", type=int, default=3)
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_hazards)

    p = sub.add_parser("fork", help="copy a run at event N into a new run (a counterfactual branch), with lineage in the graph")
    p.add_argument("run")
    p.add_argument("--at", type=int, required=True, help="events up to and including this seq are frozen history")
    p.add_argument("--name", default=None)
    p.add_argument("--store", default=DEFAULT_STORE)
    p.set_defaults(fn=cmd_fork)

    p = sub.add_parser("intervene", help="mark an event wrong, or override a field of its step, in a fork")
    p.add_argument("fork")
    p.add_argument("--event", required=True, help="event seq, or step:<id>")
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--mark-wrong", action="store_true")
    g.add_argument("--set", dest="set_", metavar="FIELD=VALUE", help="override an argument of the step (JSON value)")
    p.add_argument("--store", default=DEFAULT_STORE)
    p.set_defaults(fn=cmd_intervene)

    p = sub.add_parser("taint", help="mark the descendant cone of a fork's interventions and report tainted versus untouched")
    p.add_argument("fork")
    p.add_argument("--store", default=DEFAULT_STORE)
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_taint)

    p = sub.add_parser("replay", help="re-execute ONLY the tainted events of a fork, reusing recorded events for the rest")
    p.add_argument("fork")
    p.add_argument("--executor", choices=["recorded", "scripted", "live"], default="scripted")
    p.add_argument("--name", default=None, help="name of the replayed run (default: <fork>-replay)")
    p.add_argument("--store", default=DEFAULT_STORE)
    p.set_defaults(fn=cmd_replay_fork)

    p = sub.add_parser("diff", help="compare two runs: added, removed and changed events, divergent versions, test flips, share reused")
    p.add_argument("run_a")
    p.add_argument("run_b")
    p.add_argument("--store", default=DEFAULT_STORE)
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_diff)

    p = sub.add_parser("waste", help="how much work did not contribute to the final outcome, per agent, from recorded fields only")
    p.add_argument("run")
    p.add_argument("--store", default=DEFAULT_STORE)
    p.add_argument("--explain", action="store_true", help="list why each non-contributing event was excluded")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_waste)

    p = sub.add_parser("reproduce", help="reproduce one choice of the incident view (original, ada, cy, both) from scratch in an isolated temporary store")
    p.add_argument("choice", choices=["original", "ada", "cy", "both"])
    p.add_argument("--store", default=None, help="write to this store instead of a temporary one (existing run names are never reused)")
    p.add_argument("--full", action="store_true", help="also re-execute the whole scenario from scratch and compare it with the incremental replay")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_reproduce)

    p = sub.add_parser("counts", help="per-type node and edge counts of a run (the Phase 1 acceptance query)")
    p.add_argument("run")
    p.add_argument("--store", default=DEFAULT_STORE)
    p.set_defaults(fn=cmd_counts)


def cmd_record(args) -> int:
    from blackbox.store import StoreLocked
    from blackbox.trace.recorder import record
    from blackbox.trace.scenarios import SCENARIOS

    run = args.run or args.scenario
    try:
        if args.events is not None:
            from blackbox.trace.ingest import import_trace
            summary = import_trace(args.events, run or args.events.stem, args.store or "runs/import.rl")
        else:
            scenario = SCENARIOS[args.scenario]()
            summary = record(scenario, run, args.store or DEFAULT_STORE, kind="recorded" if scenario.planted else "control")
    except (ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except StoreLocked as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 5
    print(json.dumps(summary, indent=2))
    return 0


def cmd_reproduce(args) -> int:
    from blackbox.store import StoreLocked
    from blackbox.trace import fullrerun, incident, reproduce

    choice = next(c for c in incident.CHOICES if c["id"] == args.choice)
    try:
        summary = reproduce.reproduce(args.choice, args.store)
        full = None
        if args.full and choice["replay"]:
            import shutil
            import tempfile
            from blackbox.store import open_store
            with tempfile.TemporaryDirectory(prefix="bbx-full-") as tmp:
                shutil.copy(reproduce.COMMITTED, Path(tmp) / "t.rl")
                conn = open_store(Path(tmp) / "t.rl", read_only=True)
                try:
                    full = fullrerun.compare(conn, choice)
                finally:
                    conn.close()
    except (ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except StoreLocked as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 5
    if args.json:
        print(json.dumps({**summary, "full_rerun": full}, indent=2))
    else:
        print(reproduce.render(summary, choice))
        if full:
            ok = lambda b: "same" if b else "DIFFERENT"  # noqa: E731
            print(f"  full rerun from scratch ({full['executed_from_scratch']} events executed, against {full['executed_incrementally']} incrementally): "
                  f"event keys {ok(full['same_event_keys'])}, payload hashes {ok(full['same_payload_hashes'])}, parent edges {ok(full['same_parent_edges'])}, "
                  f"final files {ok(full['same_final_files'])}, {full['tests_compared']} test outcomes {ok(full['same_test_outcomes'])}")
    return 0 if summary["intact"] and summary["matches_committed"] is not False and (full is None or full["equal"]) else 1


def cmd_edit_bases(args) -> int:
    from blackbox.store import open_store
    from blackbox.trace.ingest import EDIT_BASES

    conn = open_store(args.store, read_only=True)
    try:
        row = conn.execute("MATCH (r:Run {id: $run}) RETURN r.kind AS kind", {"run": args.run}).fetchone()
        if row is None or row["kind"] != "imported":
            print(f"error: expected an imported run named {args.run!r}", file=sys.stderr)
            return 2
        rows = [r.data() for r in conn.execute(EDIT_BASES, {"run": args.run}).fetchall()]
        print(json.dumps(rows, indent=2))
        return 0
    finally:
        conn.close()


def cmd_runs(args) -> int:
    from blackbox.store import open_store

    conn = open_store(args.store, read_only=True)
    rows = [r.data() for r in conn.execute(
        "MATCH (r:Run) OPTIONAL MATCH (r)-[f:FORKED_FROM]->(p:Run) "
        "RETURN r.id AS run, r.kind AS kind, r.events AS events, p.id AS forked_from, f.at_seq AS at_seq, r.scenario AS scenario "
        "ORDER BY run").fetchall()]
    conn.close()
    if args.json:
        print(json.dumps(rows, indent=2))
    else:
        for r in rows:
            fork = f"  forked from {r['forked_from']} at seq {r['at_seq']}" if r["forked_from"] else ""
            print(f"{r['run']:<22} {r['kind']:<10} {r['events']:>4} events  scenario={r['scenario']}{fork}")
    return 0


def cmd_counts(args) -> int:
    from blackbox.store import open_store
    from blackbox.trace.counts import run_counts

    conn = open_store(args.store, read_only=True)
    print(json.dumps(run_counts(conn, args.run), indent=2))
    conn.close()
    return 0


def cmd_blame(args) -> int:
    from blackbox.store import open_store
    from blackbox.trace import blame, render

    conn = open_store(args.store, read_only=True)
    try:
        result = blame.blame(conn, args.run, args.target, top=args.top)
    except LookupError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    finally:
        conn.close()
    print(json.dumps(result, indent=2) if args.json else render.blame(result))
    return 0


def cmd_hazards(args) -> int:
    from blackbox.store import StoreLocked, open_store
    from blackbox.trace import hazards, render

    try:
        conn = open_store(args.store, read_only=args.no_write)
    except StoreLocked as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 5
    try:
        found = hazards.find(conn, args.run, args.min_loop)
        if not args.no_write:
            conn.autocommit = False
            try:
                found["recorded"] = hazards.materialise(conn, args.run, found)
                conn.commit()
            except BaseException:
                conn.rollback()
                raise
            finally:
                conn.autocommit = True
    finally:
        conn.close()
    print(json.dumps(found, indent=2) if args.json else render.hazards(found))
    # exit 3 = a supported finding. A stale read whose change survived, or an edit that could not be assessed, is reported but is not one.
    return 0 if not (found["clobbered"] or found["loops"] or found["hallucinations"]) else 3


def _writable(store):
    from blackbox.store import StoreLocked, open_store
    try:
        return open_store(store)
    except StoreLocked as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise SystemExit(5)


def _tx(conn, fn):
    conn.autocommit = False
    try:
        out = fn()
        conn.commit()
        return out
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.autocommit = True


def cmd_fork(args) -> int:
    from blackbox.trace import fork

    conn = _writable(args.store)
    try:
        name = args.name or f"{args.run}-fork-{args.at}"
        print(json.dumps(_tx(conn, lambda: fork.fork_run(conn, args.run, name, args.at)), indent=2))
    except (ValueError, LookupError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    finally:
        conn.close()
    return 0


def cmd_intervene(args) -> int:
    from blackbox.trace import fork

    conn = _writable(args.store)
    try:
        fields = None
        if args.set_:
            key, _, value = args.set_.partition("=")
            try:
                fields = {key: json.loads(value)}
            except json.JSONDecodeError:
                fields = {key: value}
        print(json.dumps(_tx(conn, lambda: fork.intervene(conn, args.fork, args.event, mark_wrong=args.mark_wrong, set_fields=fields)), indent=2))
    except (ValueError, LookupError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    finally:
        conn.close()
    return 0


def cmd_taint(args) -> int:
    from blackbox.trace import fork

    conn = _writable(args.store)
    try:
        res = _tx(conn, lambda: fork.taint(conn, args.fork))
    except (ValueError, LookupError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    finally:
        conn.close()
    if args.json:
        print(json.dumps(res, indent=2))
    else:
        print(f"TAINT  fork={res['run']}  interventions at: {', '.join(res['intervention_steps'])}")
        print(f"  tainted {res['tainted_events']} of {res['total_events']} events ({100 * res['tainted_events'] / res['total_events']:.1f}%); "
              f"{res['untouched_events']} untouched and reusable")
        print("  by agent: " + ", ".join(f"{a} {n}" for a, n in res["by_agent"].items()))
        print("  by kind : " + ", ".join(f"{k} {n}" for k, n in res["by_kind"].items()))
    return 0


def cmd_replay_fork(args) -> int:
    from blackbox.trace import diff as tdiff
    from blackbox.trace import replay as treplay
    from blackbox.trace.engine import ReplayLeak
    from blackbox.trace.scenarios import SCENARIOS

    conn = _writable(args.store)
    try:
        meta = conn.execute("MATCH (r:Run {id: $r}) RETURN r.scenario AS sc, r.parent AS parent, r.at_seq AS at", {"r": args.fork}).single()
        if meta is None:
            print(f"error: no run {args.fork!r}", file=sys.stderr)
            return 2
        scenario = next((s for make in SCENARIOS.values() if (s := make()).name == meta["sc"]), None)
        if scenario is None:
            print("error: replay requires an executable scenario; use edit-bases for imported traces", file=sys.stderr)
            return 2
        name = args.name or f"{args.fork}-replay"
        try:
            result = treplay.replay(conn, scenario, args.fork, args.executor)
        except NotImplementedError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 4
        except ReplayLeak as exc:
            print(f"error: replay leak: {exc}", file=sys.stderr)
            return 6
        _tx(conn, lambda: treplay.commit_replay(conn, result, args.fork, name, meta["parent"], meta["at"]))
        print(f"REPLAY  {args.fork} -> {name}  (executor: {args.executor})")
        print(f"  re-executed {result.reexecuted_events} events, reused {result.reused_events} recorded events, inserted {result.inserted_events} new, "
              f"{result.removed_events} recorded events no longer occur")
        print(f"  -> {result.reexecuted_pct}% of the {result.recorded_total} recorded events were re-executed")
        tr = [e for e in result.engine.events if e.kind == "test_run"]
        if tr:
            import json as _j
            failed = _j.loads(tr[-1].payload)["failed"]
            print(f"  final test run: {'ALL GREEN' if not failed else str(len(failed)) + ' failing'}")
        print(f"  compare with: python -m blackbox diff {meta['parent']} {name}")
    finally:
        conn.close()
    return 0


def cmd_diff(args) -> int:
    from blackbox.store import open_store
    from blackbox.trace import diff as tdiff

    conn = open_store(args.store, read_only=True)
    try:
        d = tdiff.diff(conn, args.run_a, args.run_b)
    finally:
        conn.close()
    print(json.dumps(d, indent=2) if args.json else tdiff.render(d))
    return 0


def cmd_waste(args) -> int:
    from blackbox.store import open_store
    from blackbox.trace import waste

    conn = open_store(args.store, read_only=True)
    try:
        res = waste.analyse(conn, args.run)
        summary = waste.summarise(res)
    finally:
        conn.close()
    if args.json:
        print(json.dumps({"summary": summary, "events": res["events"] if args.explain else None}, indent=2))
    else:
        print(waste.render(summary, res, explain=args.explain))
    return 0
