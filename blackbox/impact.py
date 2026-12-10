"""Impact of changing a Python symbol: who calls it, which public APIs that reaches, which tests to run and why, and what usually changes with it.

Three kinds of evidence are kept apart on purpose, and every answer says which one it is built from:

    structure   the call graph of the source at this revision (transitive callers with hop counts and exact paths, reachable public APIs)
    tests       either measured coverage (`COVERS` edges recorded by running the tests) or, with no coverage, static references from test code
    history     files that changed together in Git. Co-change is a statistic about the past, never a dependency. A co-changing file with
                no import or call path to the target is reported in its own list and labelled as history only.

What it does NOT know is reported, not hidden: unresolved call sites, a symbol it cannot find, a file that is not Python, tests with no coverage.
An empty `tests` list is "none found", never "safe": a selection with no coverage is `pending`, not a pass.
"""
from __future__ import annotations

import ast
import re
from collections import defaultdict, deque
from pathlib import Path

from blackbox import astgraph, history

MAX_HOPS = 6
SUPPORTED = (".py",)


class Index:
    """Everything needed to answer impact queries for one target tree, built once."""

    def __init__(self, target: Path, package: str, conn=None, hist=None):
        self.target, self.package = Path(target), package
        self.graph = astgraph.build_code_graph(self.target, package, improved=True)
        self.by_id = self.graph.by_id()
        self.callers: dict[str, list[tuple[str, dict]]] = defaultdict(list)
        for (a, b), info in self.graph.calls.items():
            self.callers[b].append((a, info))
        self.coverage: dict[str, set[str]] = defaultdict(set)         # symbol id -> tests that executed it (measured)
        self.has_coverage = False
        if conn is not None:
            for r in conn.execute("MATCH (t:TestCase)-[:COVERS]->(s:Symbol) RETURN s.id AS s, t.id AS t").fetchall():
                d = r.data()
                self.coverage[d["s"]].add(d["t"])
                self.has_coverage = True
        self.reexported = self._reexported()
        self.static_refs = self._static_test_refs()
        self.hist = hist                                              # a history index connection (blackbox.history), or None

    def _reexported(self) -> set[str]:
        """Symbols the package exports at its top level (`from .x import y` in __init__.py): its public surface by declaration."""
        init = self.target / self.package / "__init__.py"
        out: set[str] = set()
        if not init.exists():
            return out
        tree = ast.parse(init.read_text(encoding="utf-8"))
        for n in tree.body:
            if isinstance(n, ast.ImportFrom):
                base = (f"{self.package}.{n.module}" if n.level and n.module else n.module or self.package)
                for a in n.names:
                    q = f"{base}.{a.name}"
                    if q in self.by_id:
                        out.add(q)
        return out

    # ------------------------------------------------------------------------------------------ static test references
    def _static_test_refs(self) -> dict[str, set[str]]:
        """symbol id -> test node ids whose code names it. No test is run to produce this.

        A name in test code is mapped to a project symbol three ways, strongest first: through its import (`from pkg import name`, `import pkg` then
        `pkg.name`), following re-exports in `__init__` files; as a class, which stands for its `__init__`; and, weakest, as a method name that only one
        project class defines (the receiver's type is not inferred, so these references are labelled `method-name` in `self.ref_kind`)."""
        refs: dict[str, set[str]] = defaultdict(set)
        self.ref_kind: dict[tuple[str, str], str] = {}
        tests_dir = self.target / "tests"
        if not tests_dir.exists():
            return refs
        exports = getattr(self.graph, "exports", {}) or {}
        unique_method: dict[str, str] = {}
        owners: dict[str, list[str]] = defaultdict(list)
        for s in self.graph.symbols:
            if s.kind == "method":
                owners[s.qname.rsplit(".", 1)[-1]].append(s.id)
        for name, ids in owners.items():
            if len(ids) == 1 and not (name.startswith("__") and name.endswith("__")):
                unique_method[name] = ids[0]

        def to_symbols(q: str | None) -> list[str]:
            if not q:
                return []
            q = exports.get(q.rsplit(".", 1)[0], {}).get(q.rsplit(".", 1)[-1], q) if q not in self.by_id else q
            if q not in self.by_id:
                return []
            sym = self.by_id[q]
            if sym.kind == "class":
                init = f"{q}.__init__"
                return [init] if init in self.by_id else []
            return [q]

        for f in sorted(tests_dir.rglob("test_*.py")):
            try:
                tree = ast.parse(f.read_text(encoding="utf-8", errors="replace"))
            except SyntaxError:
                continue
            rel = f.relative_to(self.target).as_posix()
            imported: dict[str, str] = {}
            for n in ast.walk(tree):
                if isinstance(n, ast.ImportFrom) and n.module and not n.level:
                    for a in n.names:
                        imported[a.asname or a.name] = f"{n.module}.{a.name}"
                elif isinstance(n, ast.Import):
                    for a in n.names:
                        imported[a.asname or a.name.split(".")[0]] = a.name if a.asname else a.name.split(".")[0]

            def visit(fn, node_id):
                for n in ast.walk(fn):
                    if isinstance(n, ast.Name) and n.id in imported:
                        for s in to_symbols(imported[n.id]):
                            refs[s].add(node_id)
                            self.ref_kind.setdefault((s, node_id), "import")
                    elif isinstance(n, ast.Attribute):
                        base = n.value.id if isinstance(n.value, ast.Name) else None
                        hit = False
                        if base in imported:
                            for s in to_symbols(f"{imported[base]}.{n.attr}"):
                                refs[s].add(node_id)
                                self.ref_kind.setdefault((s, node_id), "import")
                                hit = True
                        if not hit and n.attr in unique_method:
                            s = unique_method[n.attr]
                            refs[s].add(node_id)
                            self.ref_kind.setdefault((s, node_id), "method-name")

            for fn in [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name.startswith("test")]:
                visit(fn, f"{rel}::{fn.name}")
        return refs
    # ------------------------------------------------------------------------------------------ resolving the question
    def resolve(self, query: str, text: bool = False) -> dict:
        q = query.strip()
        if q in self.by_id:
            return {"kind": "symbol", "symbols": [q], "candidates": []}
        norm = q.replace("\\", "/")
        if norm.endswith(SUPPORTED) or "/" in norm:
            syms = [s.id for s in self.graph.symbols if s.file == norm and s.kind != "class"]
            if syms:
                return {"kind": "file", "symbols": syms, "candidates": []}
            if not norm.endswith(SUPPORTED):
                return {"kind": "unsupported", "symbols": [], "candidates": [], "reason": f"{norm} is not a Python file; this index covers .py only"}
            return {"kind": "unknown", "symbols": [], "candidates": [], "reason": f"no symbol or file {norm!r} in the index of package {self.package!r}"}
        cands = self.search(q) if text or " " in q else []
        if cands:
            return {"kind": "text", "symbols": [], "candidates": cands}
        tail = [s.id for s in self.graph.symbols if s.id.endswith("." + q)]
        if len(tail) == 1:
            return {"kind": "symbol", "symbols": tail, "candidates": []}
        return {"kind": "unknown", "symbols": [], "candidates": [{"symbol": t, "score": 0.0} for t in tail[:5]],
                "reason": f"{q!r} matches " + (f"{len(tail)} symbols (ambiguous)" if tail else "nothing in the index")}

    def search(self, wording: str, k: int = 5) -> list[dict]:
        """Optional local text search: rank symbols by word overlap with their name, signature and docstring. No model, no network."""
        words = {w for w in re.findall(r"[a-z0-9]+", wording.lower()) if len(w) > 2}
        out = []
        for s in self.graph.symbols:
            hay = set(re.findall(r"[a-z0-9]+", f"{s.qname} {s.signature}".lower().replace("_", " ")))
            score = len(words & hay) / max(1, len(words))
            if score:
                out.append({"symbol": s.id, "score": round(score, 3), "file": s.file})
        return sorted(out, key=lambda c: (-c["score"], c["symbol"]))[:k]

    # ------------------------------------------------------------------------------------------ structure
    def transitive_callers(self, targets: list[str], max_hops: int = MAX_HOPS) -> list[dict]:
        """Breadth-first over reversed CALLS: each caller once, with its fewest-hop path and how each edge was resolved."""
        best: dict[str, dict] = {}
        queue = deque((t, [t], []) for t in targets)
        seen = set(targets)
        while queue:
            node, path, res = queue.popleft()
            if len(path) - 1 >= max_hops:
                continue
            for caller, info in sorted(self.callers.get(node, []), key=lambda x: x[0]):
                if caller in seen:
                    continue
                seen.add(caller)
                p, r = [caller, *path], [info["resolution"], *res]
                best[caller] = {"symbol": caller, "hops": len(p) - 1, "path": p, "resolution": r, "file": self.by_id[caller].file}
                queue.append((caller, p, r))
        return sorted(best.values(), key=lambda c: (c["hops"], c["symbol"]))

    def is_public(self, qname: str) -> bool:
        return not any(part.startswith("_") and not part.startswith("__") for part in qname.split(".")) and not qname.rsplit(".", 1)[-1].startswith("_")

    # ------------------------------------------------------------------------------------------ tests
    def ranked_tests(self, targets: list[str], callers: list[dict], use_coverage: bool = True) -> list[dict]:
        """Tests ranked by how close they are to the change, each with its reasons. Coverage is optional and, when used, says so per test."""
        score: dict[str, float] = defaultdict(float)
        why: dict[str, list[str]] = defaultdict(list)
        distance = {t: 0 for t in targets} | {c["symbol"]: c["hops"] for c in callers}
        for sym, hops in distance.items():
            weight = 1.0 if hops == 0 else 0.75 / hops
            label = "executes the changed symbol" if hops == 0 else f"executes a caller {hops} hop(s) away ({sym})"
            if use_coverage and self.has_coverage:
                for t in self.coverage.get(sym, ()):
                    score[t] = max(score[t], weight)
                    why[t].append(f"measured coverage: {label}")
            for t in self.static_refs.get(sym, ()):
                weak = self.ref_kind.get((sym, t)) == "method-name"
                w = (0.9 if hops == 0 else 0.6 / hops) * (0.5 if weak else 1.0)
                score[t] = max(score[t], w)
                how = "static reference (method name unique in the project; receiver type not inferred)" if weak else "static reference"
                why[t].append(f"{how}: test code names {'the changed symbol' if hops == 0 else 'a caller ' + str(hops) + ' hop(s) away (' + sym + ')'}")
        return [{"test": t, "score": round(s, 3), "reasons": sorted(set(why[t]))} for t, s in sorted(score.items(), key=lambda kv: (-kv[1], kv[0]))]

    # ------------------------------------------------------------------------------------------ the answer
    def impact(self, query: str, max_hops: int = MAX_HOPS, text: bool = False, pick: int | None = None, use_coverage: bool = True,
               reviewers: bool = False) -> dict:
        res = self.resolve(query, text)
        out = {"query": query, "resolved_as": res["kind"], "supported": res["kind"] != "unsupported", "symbols": res["symbols"], "candidates": res["candidates"],
               "callers": [], "public_apis": [], "tests": [], "cochange": [], "history": None, "reviewers": [], "coverage_gaps": [], "unresolved": {}}
        if res.get("reason"):
            out["reason"] = res["reason"]
        if res["kind"] == "text" and pick:
            res = {"kind": "symbol", "symbols": [res["candidates"][pick - 1]["symbol"]], "candidates": res["candidates"]}
            out["symbols"], out["resolved_as"] = res["symbols"], "text -> symbol"
        if not out["symbols"]:
            out["unresolved"] = self._unresolved()
            return out
        callers = self.transitive_callers(out["symbols"], max_hops)
        out["callers"] = callers
        out["public_apis"] = [c for c in callers if self.is_public(c["symbol"]) and (not self.callers.get(c["symbol"]) or c["symbol"] in self.reexported)]
        out["tests"] = self.ranked_tests(out["symbols"], callers, use_coverage)
        files = {self.by_id[s].file for s in out["symbols"]} | {c["file"] for c in callers}
        gaps = []
        if not out["tests"]:
            gaps.append("no test is known to exercise this symbol or its callers: an empty selection is NOT a pass")
        uncovered = sorted({c["symbol"] for c in callers if not self.coverage.get(c["symbol"]) and not self.static_refs.get(c["symbol"])})
        if uncovered:
            gaps.append(f"{len(uncovered)} caller(s) have no test evidence: {', '.join(uncovered[:5])}")
        if use_coverage and not self.has_coverage:
            gaps.append("no measured coverage in the store: tests come from static references only")
        out["unresolved"] = self._unresolved()
        if out["unresolved"]["calls"]:
            gaps.append(f"{out['unresolved']['calls']} call site(s) could not be resolved to a project symbol and are not in the callers list")
        if self.hist is not None:
            tfiles = {self.by_id[s].file for s in out["symbols"]}
            out["history"] = history.window(self.hist, tfiles)
            co = history.cochange(self.hist)
            linked = self._file_reachable(tfiles)
            for key, v in sorted(co.items(), key=lambda kv: (-kv[1]["support"], sorted(kv[0]))):
                if not key & tfiles or v["support"] < 2 or v["confidence"] < 0.5:
                    continue
                other = next(iter(key - tfiles)) if key - tfiles else None
                if other and other not in linked:
                    out["cochange"].append({"file": other, "support": v["support"], "confidence": v["confidence"], "commits": v["commits"],
                                            "evidence": "history only: changed together in Git, with no import or call path between the files"})
            if reviewers:
                out["reviewers"] = history.authors(self.hist, files | {c["file"] for c in out["cochange"]})
        else:
            gaps.append("no Git history index: co-change, history window and reviewers are unavailable")
        out["coverage_gaps"] = gaps
        return out

    def _unresolved(self) -> dict:
        return {"calls": self.graph.unresolved_calls, "external": self.graph.external_calls, "resolved": self.graph.resolved_calls}

    def _file_reachable(self, files: set[str]) -> set[str]:
        """Files connected to `files` by any chain of calls, in either direction: a known dependency path, so not 'history only'."""
        adj: dict[str, set[str]] = defaultdict(set)
        for (a, b) in self.graph.calls:
            fa, fb = self.by_id[a].file, self.by_id[b].file
            if fa != fb:
                adj[fa].add(fb)
                adj[fb].add(fa)
        seen, todo = set(files), list(files)
        while todo:
            f = todo.pop()
            for g in adj[f]:
                if g not in seen:
                    seen.add(g)
                    todo.append(g)
        return seen - files


def render(r: dict) -> str:
    lines = [f"IMPACT  {r['query']}  (resolved as {r['resolved_as']})"]
    if not r["supported"] or not r["symbols"]:
        lines.append(f"  nothing to report: {r.get('reason', 'no symbol')}")
        for c in r["candidates"]:
            lines.append(f"    candidate: {c['symbol']} (score {c['score']})")
        lines.append(f"  unresolved call sites in the index: {r['unresolved'].get('calls', 0)}")
        return "\n".join(lines)
    lines.append("  changed: " + ", ".join(r["symbols"]))
    lines.append(f"  callers ({len(r['callers'])}, structure):")
    for c in r["callers"][:12]:
        lines.append(f"    {c['hops']} hop(s)  {' <- '.join(reversed(c['path']))}   [{', '.join(reversed(c['resolution']))}]")
    lines.append(f"  public APIs reached ({len(r['public_apis'])}): " + (", ".join(f"{c['symbol']} ({c['hops']})" for c in r["public_apis"][:8]) or "none"))
    lines.append(f"  tests ({len(r['tests'])}, ranked):")
    for t in r["tests"][:10]:
        lines.append(f"    {t['score']:<5} {t['test']}   -- {'; '.join(t['reasons'][:2])}")
    if r["history"] is not None:
        lines.append(f"  history: {r['history']['commits']} commit(s) touching the changed file(s), {r['history']['first']} to {r['history']['last']}")
        for c in r["cochange"]:
            lines.append(f"    co-changes (history only): {c['file']}  support {c['support']}, confidence {c['confidence']}")
    if r["reviewers"]:
        lines.append("  reviewers (local Git history, scoped to the affected files): " + ", ".join(f"{a['author']} ({a['commits']})" for a in r["reviewers"]))
    for g in r["coverage_gaps"]:
        lines.append(f"  gap: {g}")
    return "\n".join(lines)
