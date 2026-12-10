"""Evaluation 2: pre-edit coordination on public repositories.

Question: when one session holds a file and another is about to edit a different one, which policies notice that the two files belong to the same task?
Ground truth for "belong together" is history the policy could not see: the co-change model is learned from the FIRST 80% of a repository's commits
and the pairs are drawn from the LATER 20%. Historical co-change measures coupling, not breakage: whether two files that changed together would have
broken each other is a different question that needs the repositories' tests, and this evaluation does not answer it (see the report).

Protocol (evals/coordination/repos.json, fixed before any full run):
  positives  every pair of source files changed together by one task-sized evaluation commit (2 to 10 source files)
  negatives  pairs of files that were both active in the evaluation window but never changed together there, sampled with a fixed seed, as many as positives
  policies   same-file, same-directory, graph-only (imports and calls, at most 2 hops), co-change-only (learned, thresholded), combined (graph or co-change)
All policies are scored on the IDENTICAL candidate pairs. `combined` is `blackbox.claims.decide` itself, so what is measured is what ships.
"""
from __future__ import annotations

import csv
import json
import random
import shutil
import statistics
import subprocess
import tempfile
import time
from collections import defaultdict
from pathlib import Path

from blackbox import astgraph, claims, history

ROOT = Path(__file__).resolve().parents[2]
REPOS = ROOT / "evals" / "coordination" / "repos.json"
POLICIES = ["same-file", "same-directory", "graph-only", "co-change-only", "combined"]


def git(repo: Path, *args: str) -> str:
    out = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, encoding="utf-8", errors="replace")
    if out.returncode != 0:
        raise RuntimeError(f"git {' '.join(args[:3])} failed: {out.stderr.strip()[:300]}")
    return out.stdout


# ---------------------------------------------------------------------------------------------- history -> train / eval
def canonical_commits(commits: list[dict], exts: tuple[str, ...]) -> list[dict]:
    """Commits restricted to source files, with renames followed so one file keeps one name (its latest)."""
    rename: dict[str, str] = {}
    for c in commits:
        for t in c["touched"]:
            if t["status"] == "R" and t["old"]:
                for k, v in list(rename.items()):
                    if v == t["old"]:
                        rename[k] = t["path"]
                rename[t["old"]] = t["path"]
    out = []
    for c in commits:
        files = sorted({rename.get(t["path"], t["path"]) for t in c["touched"] if t["path"].endswith(exts) and t["status"] != "D"})
        out.append({"id": c["id"], "files": files, "at": c["at"]})
    return out


def learn(train: list[dict]) -> dict[frozenset, dict]:
    """The co-change model, from the training commits only."""
    per_file: dict[str, int] = defaultdict(int)
    pair: dict[frozenset, list[str]] = defaultdict(list)
    for c in train:
        fs = c["files"]
        if not 1 < len(fs) <= claims.COCHANGE_MAX_FILES_PER_COMMIT:
            continue
        for f in fs:
            per_file[f] += 1
        for i, a in enumerate(fs):
            for b in fs[i + 1:]:
                pair[frozenset((a, b))].append(c["id"])
    return {k: {"support": len(v), "confidence": round(len(v) / min(per_file[min(k)], per_file[max(k)]), 3), "commits": [s[:10] for s in v]} for k, v in pair.items()}


def sample_pairs(eval_commits: list[dict], existing: set[str], seed: int, cap: int = 300) -> tuple[list[tuple[str, str]], list[tuple[str, str]], dict]:
    task = [c for c in eval_commits if 2 <= len(c["files"]) <= 10]
    positives: dict[frozenset, str] = {}
    excluded = {"task_commits": len(task), "pairs_with_a_file_missing_at_the_pinned_revision": 0}
    for c in task:
        fs = [f for f in c["files"]]
        for i, a in enumerate(fs):
            for b in fs[i + 1:]:
                if a in existing and b in existing:
                    positives.setdefault(frozenset((a, b)), c["id"])
                else:
                    excluded["pairs_with_a_file_missing_at_the_pinned_revision"] += 1
    active = sorted({f for c in eval_commits for f in c["files"] if f in existing})
    together = {frozenset((a, b)) for c in eval_commits for i, a in enumerate(c["files"]) for b in c["files"][i + 1:]}
    rnd = random.Random(seed)
    pos = sorted(tuple(sorted(k)) for k in positives)
    if len(pos) > cap:
        pos = sorted(rnd.sample(pos, cap))
    negatives: set[tuple[str, str]] = set()
    tries = 0
    while len(negatives) < len(pos) and tries < 200000 and len(active) > 1:
        a, b = rnd.sample(active, 2)
        if frozenset((a, b)) not in together:
            negatives.add(tuple(sorted((a, b))))
        tries += 1
    excluded["files_active_in_the_window"] = len(active)
    return pos, sorted(negatives), excluded


# ---------------------------------------------------------------------------------------------- policies
def flags(policy: str, a: str, b: str, cp_static: claims.Coupling | None, cp_hist: claims.Coupling | None, cp_both: claims.Coupling | None) -> bool | None:
    """Does the policy raise a hold or advisory for session B about to edit b while session A holds a? None = the policy cannot judge (no index)."""
    if policy == "same-file":
        return a == b
    if policy == "same-directory":
        return Path(a).parent == Path(b).parent
    cp = {"graph-only": cp_static, "co-change-only": cp_hist, "combined": cp_both}[policy]
    if cp is None:
        return None
    if a not in cp.files or b not in cp.files:
        return None
    claim = [{"session": "A", "path": a, "claim_id": "c", "expires_at": "x"}]
    return claims.decide("B", b, claim, cp)["decision"] in ("advise", "hold")


def build_couplings(files: set[str], static: dict, cochange: dict, has_graph: bool):
    cp_hist = claims.Coupling(files=set(files), static={}, cochange=cochange)
    cp_static = claims.Coupling(files=set(files), static=static, cochange={}) if has_graph else None
    cp_both = claims.Coupling(files=set(files), static=static, cochange=cochange)
    return cp_static, cp_hist, cp_both


def score(pos, neg, cps) -> tuple[dict, list[dict], list[float]]:
    summary, rows, lat = {}, [], []
    for pol in POLICIES:
        tp = fp = skipped = 0
        for kind, pairs in (("positive", pos), ("negative", neg)):
            for a, b in pairs:
                t0 = time.perf_counter_ns()
                f = flags(pol, a, b, *cps)
                dt = (time.perf_counter_ns() - t0) / 1e6
                if pol == "combined":
                    lat.append(dt)
                rows.append({"policy": pol, "kind": kind, "a": a, "b": b, "flagged": f})
                if f is None:
                    skipped += 1
                elif f and kind == "positive":
                    tp += 1
                elif f:
                    fp += 1
        judged_pos = sum(1 for r in rows if r["policy"] == pol and r["kind"] == "positive" and r["flagged"] is not None)
        judged_neg = sum(1 for r in rows if r["policy"] == pol and r["kind"] == "negative" and r["flagged"] is not None)
        summary[pol] = {"flagged_positives": tp, "positives_judged": judged_pos, "recall": round(tp / judged_pos, 3) if judged_pos else None,
                        "flagged_negatives": fp, "negatives_judged": judged_neg, "false_positive_rate": round(fp / judged_neg, 3) if judged_neg else None,
                        "advisory_rate": round((tp + fp) / (judged_pos + judged_neg), 3) if judged_pos + judged_neg else None, "not_judged": skipped}
    return summary, rows, lat


def evaluate_history(commits: list[dict], existing: set[str], static: dict, has_graph: bool, seed: int, train_fraction: float = 0.8) -> dict:
    cut = int(len(commits) * train_fraction)
    train, evalc = commits[:cut], commits[cut:]
    model = learn(train)
    train_ids = {c["id"] for c in train}
    leaked = {sha for v in model.values() for sha in v["commits"]} - {s[:10] for s in train_ids}
    pos, neg, excluded = sample_pairs(evalc, existing, seed)
    model_now = {k: v for k, v in model.items() if all(f in existing for f in k)}
    cps = build_couplings(existing, static, model_now, has_graph)
    summary, rows, lat = score(pos, neg, cps)
    ms = sorted(lat)
    latency = {"n": len(ms), "p50_ms": round(statistics.median(ms), 4) if ms else None, "p95_ms": round(ms[int(0.95 * (len(ms) - 1))], 4) if ms else None,
               "max_ms": round(ms[-1], 4) if ms else None}
    return {"commits": len(commits), "train_commits": len(train), "eval_commits": len(evalc), "positives": len(pos), "negatives": len(neg), "leaked_future_commits": len(leaked),
            "exclusions": excluded, "policies": summary, "latency": latency, "rows": rows,
            "model_pairs": len(model), "model_pairs_over_threshold": sum(1 for v in model.values() if v["support"] >= claims.COCHANGE_MIN_SUPPORT and v["confidence"] >= claims.COCHANGE_MIN_CONFIDENCE)}


# ---------------------------------------------------------------------------------------------- one repository
def static_graph(root: Path, package: str, existing: set[str], prefix: str) -> dict:
    g = astgraph.build_code_graph(root, package, improved=True)
    by = g.by_id()
    edges: dict[frozenset, list[dict]] = defaultdict(list)
    for (a, b), info in g.calls.items():
        fa, fb = prefix + by[a].file, prefix + by[b].file
        if fa != fb:
            edges[frozenset((fa, fb))].append({"kind": "call", "from": fa, "to": fb, "detail": f"{fa} calls {fb}"})
    for mod_file in sorted(set(s.file for s in g.symbols)):
        text = (root / mod_file).read_text(encoding="utf-8", errors="replace")
        # imports between project files: reuse the same module map as the claims graph
    mods = {Path(f).with_suffix("").as_posix().replace("/", "."): f for f in {s.file for s in g.symbols}}
    mods = {(m[:-9] if m.endswith(".__init__") else m): f for m, f in mods.items()}
    import ast
    for f in sorted(set(mods.values())):
        try:
            tree = ast.parse((root / f).read_text(encoding="utf-8", errors="replace"))
        except SyntaxError:
            continue
        pkg = ".".join(Path(f).parent.parts)
        for n in ast.walk(tree):
            cands: list[str] = []
            if isinstance(n, ast.Import):
                cands = [a.name for a in n.names]
            elif isinstance(n, ast.ImportFrom):
                base = n.module or ""
                if n.level:
                    up = pkg.split(".") if pkg else []
                    up = up[: len(up) - (n.level - 1)] if n.level > 1 else up
                    base = ".".join([*up, base]).strip(".")
                cands = [base] + [f"{base}.{a.name}" for a in n.names]
            for m in cands:
                if m in mods and mods[m] != f:
                    edges[frozenset((prefix + f, prefix + mods[m]))].append({"kind": "import", "from": prefix + f, "to": prefix + mods[m], "detail": f"{f} imports {m}"})
    return {k: v for k, v in edges.items() if all(x in existing for x in k)}


def run_repo(spec: dict, workdir: Path, seed: int, train_fraction: float = 0.8) -> dict:
    dest = workdir / spec["name"]
    if not dest.exists():
        subprocess.run(["git", "clone", "--quiet", "--no-checkout", "--filter=blob:none", spec["url"], str(dest)], check=True, capture_output=True)
    git(dest, "checkout", "--quiet", "--detach", spec["sha"])
    exts = tuple(spec["source_exts"])
    commits = canonical_commits(history._log(dest, spec["sha"], ""), exts)
    commits = [c for c in commits if c["files"]]
    existing = {f for f in git(dest, "ls-files").splitlines() if f.endswith(exts)}
    static, has_graph = {}, False
    if spec.get("package") and spec["language"] == "python" and (dest / spec["graph_root"] / spec["package"]).exists():
        root = dest / spec["graph_root"]
        static = static_graph(root, spec["package"], existing, spec["graph_root"] + "/")
        has_graph = True
    res = evaluate_history(commits, existing, static, has_graph, seed, train_fraction)
    res.update({"repo": spec["name"], "url": spec["url"], "sha": spec["sha"], "license": spec["license"], "language": spec["language"], "source_files_at_pin": len(existing),
                "graph_supported": has_graph, "static_edges": len(static),
                "note": "" if has_graph else f"graph-only is not available: the {spec['language']} sources are not indexed by the Python call-graph builder, so the combined policy here is co-change only"})
    return res


# ---------------------------------------------------------------------------------------------- smoke tier: a tiny synthetic repository
def build_smoke_repo(dest: Path) -> Path:
    """30 commits over 8 python files. a/b always change together (history coupling, no import), c imports d (static coupling), e is alone."""
    (dest / "pkg").mkdir(parents=True)
    env = ["-c", "user.name=t", "-c", "user.email=t@example.com"]

    def sh(*a):
        subprocess.run(["git", "-C", str(dest), *env, *a], check=True, capture_output=True)
    sh("init", "-q", "-b", "main")
    files = {"pkg/__init__.py": "", "pkg/a.py": "def a():\n    return 1\n", "pkg/b.py": "def b():\n    return 2\n", "pkg/c.py": "from pkg import d\n\n\ndef c():\n    return d.d()\n",
             "pkg/d.py": "def d():\n    return 4\n", "pkg/e.py": "def e():\n    return 5\n", "pkg/f.py": "def f():\n    return 6\n", "pkg/g.py": "def g():\n    return 7\n"}
    for n, t in files.items():
        (dest / n).write_text(t, encoding="utf-8")
    sh("add", "-A")
    sh("commit", "-qm", "init")
    plan = [("a", "b")] * 8 + [("c", "d")] * 3 + [("e",)] * 5 + [("f", "g")] * 2 + [("a", "b")] * 4 + [("c", "d")] * 2 + [("a", "b"), ("e", "f"), ("e", "f"), ("f", "g")]
    for i, grp in enumerate(plan):
        for g in grp:
            (dest / f"pkg/{g}.py").write_text(files[f"pkg/{g}.py"] + f"# {i}\n", encoding="utf-8")
        sh("add", "-A")
        sh("commit", "-qm", f"change {i}")
    return dest


def smoke(out: Path) -> dict:
    with tempfile.TemporaryDirectory(prefix="bbx-smoke-") as tmp:
        repo = build_smoke_repo(Path(tmp) / "repo")
        spec = {"name": "smoke", "url": str(repo), "sha": git(repo, "rev-parse", "HEAD").strip(), "license": "synthetic", "language": "python", "source_exts": [".py"],
                "graph_root": ".", "package": "pkg"}
        commits = canonical_commits(history._log(repo, spec["sha"], ""), (".py",))
        existing = {f for f in git(repo, "ls-files").splitlines() if f.endswith(".py")}
        static = static_graph(repo, "pkg", existing, "")
        res = evaluate_history(commits, existing, static, True, 20260101)
        res.update({"repo": "smoke", "sha": spec["sha"][:10], "license": "synthetic", "language": "python", "graph_supported": True, "static_edges": len(static), "source_files_at_pin": len(existing)})
    write(out, [res])
    return res


# ---------------------------------------------------------------------------------------------- output
def write(out: Path, results: list[dict]) -> None:
    out.mkdir(parents=True, exist_ok=True)
    raw = [{k: v for k, v in r.items() if k != "rows"} for r in results]
    (out / "coordination-summary.json").write_text(json.dumps(raw, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    with open(out / "coordination-per-pair.csv", "w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["repo", "policy", "kind", "a", "b", "flagged"])
        for r in results:
            for row in r["rows"]:
                w.writerow([r["repo"], row["policy"], row["kind"], row["a"], row["b"], "" if row["flagged"] is None else int(row["flagged"])])
    lines = ["# Pre-edit coordination: results", "", "Co-change learned from the first 80% of each history; pairs from the later 20%. Same candidate pairs for every policy. "
             "Historical co-change measures coupling, **not breakage**: whether the pairs would have broken each other was not measured (see Not measured).", ""]
    for r in results:
        lines += [f"## {r['repo']} ({r['language']}, {r['license']}, pinned {r['sha'][:10]})", "",
                  f"{r['commits']} source-touching commits ({r['train_commits']} train, {r['eval_commits']} evaluation); {r['source_files_at_pin']} source files at the pin; "
                  f"{r['positives']} positive and {r['negatives']} negative pairs; future commits found in the model: {r['leaked_future_commits']}. "
                  f"Co-change pairs learned: {r['model_pairs']} ({r['model_pairs_over_threshold']} over the thresholds).", ""]
        if r.get("note"):
            lines += [f"> {r['note']}", ""]
        lines += ["| policy | recall (flagged / positives) | false positives (flagged / negatives) | advisory rate | not judged |", "|---|---|---|---|---|"]
        for p in POLICIES:
            x = r["policies"][p]
            rec = f"{x['recall']} ({x['flagged_positives']}/{x['positives_judged']})" if x["recall"] is not None else "n/a"
            fpr = f"{x['false_positive_rate']} ({x['flagged_negatives']}/{x['negatives_judged']})" if x["false_positive_rate"] is not None else "n/a"
            lines.append(f"| {p} | {rec} | {fpr} | {x['advisory_rate']} | {x['not_judged']} |")
        l = r["latency"]
        lines += ["", f"Decision latency of the combined policy (`claims.decide`, {l['n']} calls): p50 {l['p50_ms']} ms, p95 {l['p95_ms']} ms, max {l['max_ms']} ms. "
                  f"Hold rate: 0 by construction, because a hold needs the same path and every pair here has two different files.",
                  f"Exclusions: {json.dumps(r['exclusions'])}", ""]
        sd, cb = r["policies"]["same-directory"], r["policies"]["combined"]
        if sd["recall"] is not None and cb["recall"] is not None:
            if sd["recall"] > cb["recall"]:
                lines += [f"> Where the simpler policy wins: `same-directory` has higher recall than `combined` here ({sd['recall']} vs {cb['recall']}), at {sd['false_positive_rate']} false positives against {cb['false_positive_rate']}.", ""]
            elif sd["recall"] == cb["recall"]:
                lines += ["> `same-directory` ties `combined` on recall here.", ""]
    lines += ["## Notes", "", "- Static edges (imports and calls) are read from the source at the PINNED revision. They are not learned from history, but they can include code written during the evaluation window, which the co-change model never saw.",
              "- Candidate pairs are co-changed files, so every positive is a pair that really belonged to one task; a pair that was independent but changed in the same commit (a drive-by edit) counts as a positive.", "",
              "## Not measured", "", "- **Breakage** (branch-alone, combined, base test runs in disposable checkouts) was not run. It needs each repository's dependencies and test suite per pair and was not attempted.",
              "- A policy that never flags anything also has zero false positives; read recall and false positives together.", ""]
    (out / "RESULTS.md").write_text("\n".join(lines), encoding="utf-8", newline="\n")


def main(out: Path | None, is_smoke: bool, args) -> int:
    if is_smoke:
        out = out or ROOT / "evals" / "coordination" / "smoke"
        r = smoke(out)
        print((out / "RESULTS.md").read_text(encoding="utf-8"))
        return 0 if r["leaked_future_commits"] == 0 else 1
    out = out or ROOT / "evals" / "coordination" / "results"
    cfg = json.loads(REPOS.read_text(encoding="utf-8"))
    seed = cfg["protocol"]["seed"]
    work = Path(args.workdir) if getattr(args, "workdir", None) else Path(tempfile.mkdtemp(prefix="bbx-coord-"))
    results = []
    for spec in cfg["repos"]:
        if getattr(args, "repos", None) and spec["name"] not in args.repos:
            continue
        print(f"== {spec['name']} ...", flush=True)
        results.append(run_repo(spec, work, seed, cfg["protocol"]["train_fraction"]))
    write(out, results)
    print((out / "RESULTS.md").read_text(encoding="utf-8"))
    if not getattr(args, "workdir", None):
        shutil.rmtree(work, ignore_errors=True)
    return 0 if all(r["leaked_future_commits"] == 0 for r in results) else 1
