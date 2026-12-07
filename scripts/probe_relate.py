"""Probe the installed Relate for every capability the causal-analysis features depend on.

Run: python scripts/probe_relate.py            (prints a markdown table; exit code 1 if any probe errors out)
The results are summarised, with workarounds, in docs/RELATE_NOTES.md. Nothing here is assumed: each row is a
statement or command that was executed against the installed version.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

import relate

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from blackbox import relatecli  # noqa: E402

RESULTS: list[tuple[str, str, str]] = []  # (area, probe, outcome)


def probe(area: str, name: str):
    def deco(fn):
        t0 = time.perf_counter()
        try:
            outcome = fn()
            if isinstance(outcome, str) and outcome.startswith("SKIPPED"):
                status = outcome
            else:
                status = "works" if outcome is None or outcome is True else f"works: {outcome}"
        except Exception as exc:  # noqa: BLE001 - the point is to record what fails
            text = str(exc)
            status = text if text.startswith("NOT TESTED") else f"FAILS: {type(exc).__name__}: {text[:140]}"
        RESULTS.append((area, name, f"{status}  [{(time.perf_counter() - t0) * 1000:.0f} ms]"))
        return fn
    return deco


def q(conn, text, params=None):
    return [r.data() for r in conn.execute(text, params or {}).fetchall()]


# ---------------------------------------------------------------------------------------------------- build a graph
N = 600
mem = relate.connect(":memory:")
mem.execute("CREATE INDEX FOR (e:Event) ON (e.id)")
mem.execute("UNWIND range(1, $n) AS i CREATE (:Event {id: i, seq: i, agent: CASE i % 3 WHEN 0 THEN 'a' WHEN 1 THEN 'b' ELSE 'c' END})", {"n": N})
mem.execute("UNWIND range(2, $n) AS i MATCH (a:Event {id: i}), (b:Event {id: i - 1}) CREATE (a)-[:DERIVED_FROM]->(b)", {"n": N})
mem.execute("UNWIND range(5, $n) AS i MATCH (a:Event {id: i}), (b:Event {id: i - 4}) CREATE (a)-[:DERIVED_FROM]->(b)", {"n": N})
mem.execute("UNWIND range(1, $n, 7) AS i MATCH (a:Event {id: i}) CREATE (a)-[:WROTE]->(:FileVersion {id: 'v' + toString(i), content: 'x'})", {"n": N})

# ---------------------------------------------------------------------------------------------------- Cypher
A = "Cypher"


@probe(A, "variable-length `-[:R*1..6]->`")
def _():
    return q(mem, "MATCH (a:Event {id: 600})-[:DERIVED_FROM*1..6]->(b) RETURN count(DISTINCT b) AS c")[0]


@probe(A, "unbounded `-[:R*]->` ancestors of the last event")
def _():
    return q(mem, "MATCH (a:Event {id: 600})-[:DERIVED_FROM*]->(b) RETURN count(DISTINCT b) AS c")[0]


@probe(A, "`shortestPath((a)-[:R*]->(b))`")
def _():
    return q(mem, "MATCH p = shortestPath((a:Event {id: 600})-[:DERIVED_FROM*]->(b:Event {id: 300})) RETURN length(p) AS hops")[0]


@probe(A, "`allShortestPaths`")
def _():
    return q(mem, "MATCH p = allShortestPaths((a:Event {id: 40})-[:DERIVED_FROM*]->(b:Event {id: 8})) RETURN count(p) AS paths")[0]


@probe(A, "`ANY SHORTEST` quantified path")
def _():
    return q(mem, "MATCH p = ANY SHORTEST (a:Event {id: 600})-[:DERIVED_FROM]->+(b:Event {id: 300}) RETURN length(p) AS hops")[0]


@probe(A, "`SHORTEST 3` (k shortest paths)")
def _():
    return q(mem, "MATCH p = SHORTEST 3 (a:Event {id: 40})-[:DERIVED_FROM]->+(b:Event {id: 8}) RETURN length(p) AS hops")


@probe(A, "`ALL SHORTEST`")
def _():
    return q(mem, "MATCH p = ALL SHORTEST (a:Event {id: 40})-[:DERIVED_FROM]->+(b:Event {id: 8}) RETURN count(p) AS paths")[0]


@probe(A, "quantified path with an inner WHERE")
def _():
    return q(mem, "MATCH p = (a:Event {id: 100})((x)-[:DERIVED_FROM]->(y:Event) WHERE y.agent <> 'zzz'){1,3}(b) RETURN count(DISTINCT b) AS c")[0]


@probe(A, "`nodes(p)`, `relationships(p)`, `length(p)`, list comprehension")
def _():
    return q(mem, "MATCH p = shortestPath((a:Event {id: 20})-[:DERIVED_FROM*]->(b:Event {id: 5})) "
                  "RETURN [n IN nodes(p) | n.id] AS ids, size(relationships(p)) AS rels, length(p) AS l")[0]


@probe(A, "pattern comprehension `[(a)-[:R]->(b) | b.id]`")
def _():
    return q(mem, "MATCH (a:Event {id: 50}) RETURN [(a)-[:DERIVED_FROM]->(b) | b.id] AS parents")[0]


@probe(A, "`EXISTS { pattern }` and `NOT EXISTS { pattern }`")
def _():
    return q(mem, "MATCH (e:Event) WHERE EXISTS { (e)-[:WROTE]->(:FileVersion) } AND NOT EXISTS { (e)-[:DERIVED_FROM]->(:Event {id: 1}) } "
                  "RETURN count(e) AS c")[0]


@probe(A, "`CALL { ... }` subquery with aggregation")
def _():
    return q(mem, "MATCH (e:Event) WHERE e.id IN [10, 20] CALL { WITH e MATCH (e)-[:DERIVED_FROM*1..3]->(x) RETURN count(DISTINCT x) AS n } "
                  "RETURN e.id AS id, n ORDER BY id")


@probe(A, "`reduce`, `collect(DISTINCT ...)`, `UNWIND`")
def _():
    return q(mem, "UNWIND [1, 2, 3] AS i WITH collect(DISTINCT i) AS xs RETURN reduce(s = 0, x IN xs | s + x) AS total")[0]


@probe(A, "`MERGE ... ON CREATE SET ... ON MATCH SET ...`")
def _():
    mem.execute("MERGE (a:Agent {id: 'z'}) ON CREATE SET a.n = 1 ON MATCH SET a.n = a.n + 1")
    mem.execute("MERGE (a:Agent {id: 'z'}) ON CREATE SET a.n = 1 ON MATCH SET a.n = a.n + 1")
    return q(mem, "MATCH (a:Agent {id: 'z'}) RETURN a.n AS n")[0]


@probe(A, "`SET n += $map`, `SET n:Label`, `REMOVE n:Label`, `DETACH DELETE`")
def _():
    mem.execute("MATCH (a:Agent {id: 'z'}) SET a += $m, a:Tainted", {"m": {"k": 1}})
    mem.execute("MATCH (a:Tainted) REMOVE a:Tainted")
    mem.execute("MATCH (a:Agent {id: 'z'}) DETACH DELETE a")
    return q(mem, "MATCH (a:Agent) RETURN count(a) AS c")[0]


@probe(A, "200 KB string property (file contents as a node property)")
def _():
    mem.execute("CREATE (:Blob {id: 'b', content: $c})", {"c": "x" * 200_000})
    return q(mem, "MATCH (b:Blob {id: 'b'}) RETURN size(b.content) AS n")[0]


@probe(A, "list-of-strings property; map property (Neo4j rejects maps)")
def _():
    mem.execute("CREATE (:L {id: 'l', xs: ['a', 'b']})")
    try:
        mem.execute("CREATE (:M {id: 'm', m: {a: 1}})")
        return "map property accepted"
    except Exception as exc:  # noqa: BLE001
        return f"list ok; map property refused ({type(exc).__name__})"


@probe(A, "`datetime()`, `toString`, `split`, `substring`")
def _():
    return q(mem, "RETURN toString(datetime()) IS NOT NULL AS dt, split('a/b/c', '/') AS s, substring('abcdef', 1, 3) AS sub")[0]


@probe(A, "aggregation by relationship property: `MATCH ()-[r:R]->() RETURN r.k, count(*)`")
def _():
    mem.execute("MATCH (a:Event {id: 3})-[r:DERIVED_FROM]->(b) SET r.rule = 'x'")
    return q(mem, "MATCH ()-[r:DERIVED_FROM]->() WHERE r.rule IS NOT NULL RETURN r.rule AS rule, count(*) AS n")


P = "Performance"


@probe(P, f"all ancestors of one event, `*` over {N} events / ~{2 * N} edges")
def _():
    t = time.perf_counter()
    n = q(mem, "MATCH (a:Event {id: 600})-[:DERIVED_FROM*]->(b) RETURN count(DISTINCT b) AS c")[0]["c"]
    return f"{n} ancestors in {(time.perf_counter() - t) * 1000:.0f} ms"


@probe(P, "descendant cone of an early event (`<-[:R*]-`)")
def _():
    t = time.perf_counter()
    n = q(mem, "MATCH (a:Event {id: 2})<-[:DERIVED_FROM*]-(b) RETURN count(DISTINCT b) AS c")[0]["c"]
    return f"{n} descendants in {(time.perf_counter() - t) * 1000:.0f} ms"


# ---------------------------------------------------------------------------------------------------- transactions
T = "Transactions"


@probe(T, "explicit transaction: rollback discards writes, commit keeps them")
def _():
    c = relate.connect(":memory:")
    c.autocommit = False
    c.execute("CREATE (:T {id: 1})")
    c.rollback()
    a = q(c, "MATCH (t:T) RETURN count(t) AS n")[0]["n"]
    c.execute("CREATE (:T {id: 2})")
    c.commit()
    return f"after rollback {a}, after commit {q(c, 'MATCH (t:T) RETURN count(t) AS n')[0]['n']}"


@probe(T, "a statement that fails mid-way leaves no partial write (single-statement atomicity)")
def _():
    c = relate.connect(":memory:")
    c.execute("CREATE CONSTRAINT FOR (t:T) REQUIRE t.id IS UNIQUE")
    c.execute("CREATE (:T {id: 1})")
    try:
        c.execute("UNWIND [2, 3, 1] AS i CREATE (:T {id: i})")
    except Exception:  # noqa: BLE001
        pass
    return f"rows after failed statement: {q(c, 'MATCH (t:T) RETURN count(t) AS n')[0]['n']} (expected 1)"


# ---------------------------------------------------------------------------------------------------- concurrency
C = "Concurrency"
tmp = Path(tempfile.mkdtemp(prefix="bbx-probe-"))


@probe(C, "second `relate.connect` to a held `.rl` in the SAME process")
def _():
    path = tmp / "held.rl"
    a = relate.connect(str(path))
    try:
        relate.connect(str(path))
        return "second connection allowed (!)"
    except relate.OperationalError as exc:
        return f"refused: {str(exc)[:60]}"
    finally:
        a.close()


@probe(C, "connection used from another thread")
def _():
    c = relate.connect(":memory:")
    box = []

    def work():
        try:
            c.execute("RETURN 1")
            box.append("allowed")
        except Exception as exc:  # noqa: BLE001
            box.append(f"refused: {type(exc).__name__}")
    t = threading.Thread(target=work)
    t.start()
    t.join()
    return box[0]


@probe(C, "second PROCESS opening a directory store that a writer holds (write)")
def _():
    path = tmp / "dirstore"
    w = relate.connect(str(path))
    w.execute("CREATE (:X {id: 1})")
    code = "import relate,sys\ntry:\n relate.connect(sys.argv[1])\n print('opened')\nexcept relate.OperationalError as e:\n print('refused')"
    out = subprocess.run([sys.executable, "-c", code, str(path)], capture_output=True, text=True).stdout.strip()
    ro = subprocess.run([sys.executable, "-c", "import relate,sys\nc=relate.connect(sys.argv[1], read_only=True)\nprint(c.execute('MATCH (x:X) RETURN count(x) AS c').single()['c'])", str(path)],
                        capture_output=True, text=True).stdout.strip()
    w.close()
    return f"second writer {out}; read-only snapshot beside the writer sees {ro} node(s)"


@probe(C, "`relate --read-only=live` follows a directory writer's commits")
def _():
    exe = relatecli.find_relate()
    path = tmp / "livedir"
    w = relate.connect(str(path))
    w.execute("CREATE (:X {id: 1})")

    def count():
        r = subprocess.run([exe, "--database", str(path), "--read-only=live", "--mode", "envelope", "MATCH (x:X) RETURN count(x) AS c"],
                           capture_output=True, text=True, env=relatecli.env())
        return json.loads(r.stdout)["rows"][0]["c"]
    before = count()
    w.execute("CREATE (:X {id: 2})")
    after = count()
    w.close()
    return f"before {before}, after another commit {after}"


# ---------------------------------------------------------------------------------------------------- fork / copy
F = "Fork (store copy)"


@probe(F, "copy of a closed `.rl` file opens and is independent")
def _():
    a = tmp / "a.rl"
    c = relate.connect(str(a))
    c.execute("CREATE (:X {id: 1})")
    c.close()
    b = tmp / "b.rl"
    shutil.copy(a, b)
    c2 = relate.connect(str(b))
    c2.execute("CREATE (:X {id: 2})")
    n2 = q(c2, "MATCH (x:X) RETURN count(x) AS n")[0]["n"]
    c2.close()
    c3 = relate.connect(str(a), read_only=True)
    n1 = q(c3, "MATCH (x:X) RETURN count(x) AS n")[0]["n"]
    return f"copy has {n2}, original still {n1}"


@probe(F, "`relate clone` of a held directory store (no need to stop the writer)")
def _():
    exe = relatecli.find_relate()
    src = tmp / "clonesrc"
    w = relate.connect(str(src))
    w.execute("CREATE (:X {id: 1})")
    dest = tmp / "clonedst.rl"
    r = subprocess.run([exe, "clone", str(src), str(dest)], capture_output=True, text=True, env=relatecli.env())
    w.close()
    return f"exit {r.returncode}"


@probe(F, "`relate clone --to-snapshot-format json` produces graph.json + manifest.json + schema mirror")
def _():
    exe = relatecli.find_relate()
    src = ROOT / "stores" / "demo-flight.rl"
    dest = tmp / "jsonclone"
    r = subprocess.run([exe, "clone", "--to-snapshot-format", "json", str(src), str(dest)], capture_output=True, text=True, env=relatecli.env())
    files = sorted(p.relative_to(dest).as_posix() for p in dest.rglob("*") if p.is_file() and "wal" not in p.parts and not p.name.startswith(".relate."))
    return f"exit {r.returncode}: {files}"


# ---------------------------------------------------------------------------------------------------- serve surfaces
S = "relate serve"


def free_port() -> int:
    import socket
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def serve(args: list[str], path: Path):
    exe = relatecli.find_relate()
    proc = subprocess.Popen([exe, "serve", "--database", str(path), *args], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                            env=relatecli.env())
    time.sleep(1.5)
    return proc


@probe(S, "Bolt (`--bolt PORT`) answers a query from the official Neo4j Python driver")
def _():
    try:
        import neo4j  # dev-only dependency of this probe
    except ImportError:
        return "SKIPPED: `pip install neo4j` to run this probe"
    path = tmp / "boltstore"
    c = relate.connect(str(path))
    c.execute("CREATE (:Event {id: 1})-[:DERIVED_FROM]->(:Event {id: 0})")
    c.close()
    port = free_port()
    proc = serve(["--bolt", str(port), "--auth", "u:p"], path)
    try:
        with neo4j.GraphDatabase.driver(f"bolt://127.0.0.1:{port}", auth=("u", "p")) as drv:
            with drv.session() as s:
                rows = s.run("MATCH (a:Event)-[:DERIVED_FROM]->(b:Event) RETURN a.id AS a, b.id AS b").data()
        return f"driver {neo4j.__version__} got {rows}"
    finally:
        proc.terminate()


@probe(S, "HTTP Query API v2 (`--http PORT`) discovery and a query")
def _():
    path = tmp / "httpstore"
    c = relate.connect(str(path))
    c.execute("CREATE (:Event {id: 1})")
    c.close()
    port = free_port()
    proc = serve(["--http", str(port), "--auth", "u:p"], path)
    try:
        import base64
        disc = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5).read())
        tok = base64.b64encode(b"u:p").decode()
        req = urllib.request.Request(f"http://127.0.0.1:{port}/db/neo4j/query/v2", data=json.dumps({"statement": "MATCH (e:Event) RETURN count(e) AS c"}).encode(),
                                     headers={"Content-Type": "application/json", "Authorization": f"Basic {tok}"})
        body = json.loads(urllib.request.urlopen(req, timeout=5).read())
        return f"discovery keys {sorted(disc)[:3]}, query -> {body.get('data', {}).get('values')}"
    finally:
        proc.terminate()


@probe(S, "MCP over HTTP (`--mcp PORT`) lists tools; with `--read-only` the write tool disappears")
def _():
    path = tmp / "mcpstore"
    c = relate.connect(str(path))
    c.execute("CREATE (:Event {id: 1})")
    c.close()
    out = []
    for flags in ([], ["--read-only"]):
        port = free_port()
        proc = serve(["--mcp", str(port), "--auth", "u:p", *flags], path if not flags else path)
        try:
            import base64
            tok = base64.b64encode(b"u:p").decode()
            hdr = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream", "Authorization": f"Basic {tok}"}

            def rpc(msg, session=None):
                h = dict(hdr)
                if session:
                    h["Mcp-Session-Id"] = session
                req = urllib.request.Request(f"http://127.0.0.1:{port}/mcp", data=json.dumps(msg).encode(), headers=h)
                resp = urllib.request.urlopen(req, timeout=5)
                text = resp.read().decode()
                body = next((ln[5:].strip() for ln in text.splitlines() if ln.startswith("data:")), text)
                return json.loads(body), resp.headers.get("Mcp-Session-Id")
            init, sid = rpc({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "p", "version": "0"}}})
            try:
                rpc({"jsonrpc": "2.0", "method": "notifications/initialized"}, sid)
            except Exception:  # noqa: BLE001 - notifications may return 202 with no body
                pass
            tools, _ = rpc({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, sid)
            out.append(sorted(t["name"] for t in tools["result"]["tools"]))
        finally:
            proc.terminate()
            time.sleep(0.5)
    return f"writable {out[0]}, read-only {out[1]}"


@probe(S, "`relate pull` / `relate push` to Neo4j or Aura")
def _():
    raise RuntimeError("NOT TESTED: needs a running Neo4j/Aura instance, which this environment does not have")


def main() -> int:
    width = max(len(p) for _, p, _ in RESULTS)
    print("| Area | Probe | Outcome |\n|---|---|---|")
    for area, name, outcome in RESULTS:
        print(f"| {area} | {name} | {outcome} |")
    bad = [r for r in RESULTS if r[2].startswith("FAILS")]
    shutil.rmtree(tmp, ignore_errors=True)
    print(f"\n{len(RESULTS)} probes, {len(bad)} unexpected failures", file=sys.stderr)
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
