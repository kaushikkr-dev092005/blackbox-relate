"""Evaluation 3: affected-test retrieval.

Question: given a function, which tests exercise it? Ground truth is an ORACLE built by running the test suite under per-test dynamic coverage
and mapping executed lines to functions. Three predictors, none of which may see the oracle or any COVERS edge:

    static-relate    blackbox.impact: static references from test code plus transitive callers over the call graph (no coverage)
    grep             tests whose source mentions the function's name as a word
    vector           cosine similarity between the function's source and each test's source, with blackbox.embedding (a frozen deterministic
                     feature-hashing model: a LEXICAL fallback, not a neural embedding; it is labelled that way wherever it appears)

All predictors score the same functions against the same candidate tests, at the same top-k (a matched budget) and at their natural result size.
The oracle is built in a different code path from the predictors and the harness refuses a predictor that has measured coverage loaded
(`guard_against_oracle`); tests pin that a contaminated predictor is detected.
"""
from __future__ import annotations

import ast
import csv
import json
import math
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections import defaultdict
from pathlib import Path

from blackbox import astgraph, impact
from blackbox.embedding import embed

ROOT = Path(__file__).resolve().parents[2]
CFG = ROOT / "evals" / "retrieval" / "pin.json"
K = 10
METHODS = ["static-relate", "grep", "vector (lexical hashing fallback)"]


class Contamination(RuntimeError):
    pass


def guard_against_oracle(index: impact.Index) -> None:
    """A predictor must be built without measured coverage. If COVERS edges reached it, every number it produces is meaningless."""
    if index.has_coverage or index.coverage:
        raise Contamination("the static predictor was built with measured coverage (COVERS edges); the oracle must stay out of every prediction path")


# ---------------------------------------------------------------------------------------------- candidate tests and their text
def collect_tests(root: Path) -> dict[str, str]:
    """test node id (`tests/x.py::test_name`) -> the source text of that test function. Parametrised variants share one node id."""
    out: dict[str, str] = {}
    for f in sorted((root / "tests").rglob("test_*.py")):
        text = f.read_text(encoding="utf-8", errors="replace")
        try:
            tree = ast.parse(text)
        except SyntaxError:
            continue
        lines = text.splitlines()
        rel = f.relative_to(root).as_posix()
        for n in tree.body:
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name.startswith("test"):
                out[f"{rel}::{n.name}"] = "\n".join(lines[n.lineno - 1:n.end_lineno])
            elif isinstance(n, ast.ClassDef) and n.name.startswith("Test"):
                for m in n.body:
                    if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef)) and m.name.startswith("test"):
                        out[f"{rel}::{n.name}::{m.name}"] = "\n".join(lines[m.lineno - 1:m.end_lineno])
    return out


def function_sources(root: Path, graph) -> dict[str, str]:
    cache: dict[str, list[str]] = {}
    out = {}
    for s in graph.symbols:
        if s.kind == "class":
            continue
        lines = cache.setdefault(s.file, (root / s.file).read_text(encoding="utf-8", errors="replace").splitlines())
        out[s.id] = "\n".join(lines[s.line_start - 1:s.line_end])
    return out


# ---------------------------------------------------------------------------------------------- the oracle (a separate code path)
def oracle_from_coverage(cov_json: Path, root: Path, graph, tests: dict[str, str]) -> dict[str, set[str]]:
    """function id -> test node ids that executed a line of it, from coverage.py's per-line contexts (dynamic_context = test_function)."""
    data = json.loads(cov_json.read_text(encoding="utf-8"))
    per_file: dict[str, list] = defaultdict(list)
    for s in graph.symbols:
        if s.kind != "class":
            per_file[s.file].append(s)
    by_context: dict[str, str] = {}
    for node in tests:
        rel, _, rest = node.partition("::")
        mod = rel[:-3].replace("/", ".")
        by_context[f"{mod}.{rest.replace('::', '.')}"] = node
    oracle: dict[str, set[str]] = defaultdict(set)
    for path, info in data["files"].items():
        key = Path(path).as_posix()
        syms = per_file.get(key) or per_file.get(next((k for k in per_file if key.endswith(k)), ""), [])
        for line, ctxs in (info.get("contexts") or {}).items():
            ln = int(line)
            inner = [s for s in syms if s.line_start < ln <= s.line_end]
            if not inner:
                continue
            sym = min(inner, key=lambda s: s.line_end - s.line_start)
            for c in ctxs:
                base = c.split("|")[0]
                node = by_context.get(base)
                if node:
                    oracle[sym.id].add(node)
    return oracle


def oracle_from_store(conn) -> dict[str, set[str]]:
    o: dict[str, set[str]] = defaultdict(set)
    for r in conn.execute("MATCH (t:TestCase)-[:COVERS]->(s:Symbol) RETURN s.id AS s, t.id AS t").fetchall():
        d = r.data()
        o[d["s"]].add(d["t"])
    return o


# ---------------------------------------------------------------------------------------------- predictors
def predict_static(index: impact.Index, fn: str, tests: dict[str, str]) -> list[str]:
    guard_against_oracle(index)
    r = index.impact(fn, use_coverage=False)
    return [t["test"] for t in r["tests"] if t["test"] in tests]


def predict_grep(fn: str, tests: dict[str, str]) -> list[str]:
    name = fn.rsplit(".", 1)[-1]
    if name.startswith("__") and name.endswith("__"):
        return []
    pat = re.compile(rf"\b{re.escape(name)}\b")
    return sorted(t for t, src in tests.items() if pat.search(src))


def _cos(a, b) -> float:
    na, nb = math.sqrt(sum(v * v for v in a)), math.sqrt(sum(v * v for v in b))
    return sum(p * q for p, q in zip(a, b)) / (na * nb) if na and nb else 0.0


def predict_vector(fn_src: str, test_vecs: dict[str, object], threshold: float = 0.2) -> list[str]:
    v = embed(fn_src)
    scored = sorted(((_cos(v, tv), t) for t, tv in test_vecs.items()), key=lambda x: (-x[0], x[1]))
    return [t for s, t in scored if s >= threshold]


# ---------------------------------------------------------------------------------------------- metrics
def prf(pred: list[str], truth: set[str], k: int | None) -> tuple[int, int, int]:
    p = pred[:k] if k else pred
    tp = len(set(p) & truth)
    return tp, len(p), len(truth)


def evaluate(root: Path, graph, oracle: dict[str, set[str]], tests: dict[str, str], index: impact.Index, k: int = K) -> dict:
    """Score every predictor on the functions that have at least one oracle test, over the same candidate tests."""
    fsrc = function_sources(root, graph)
    funcs = sorted(f for f in oracle if oracle[f] and f in fsrc and f in index.by_id)
    test_vecs = {t: embed(src) for t, src in tests.items()}
    rows, runtime = [], defaultdict(float)
    for fn in funcs:
        truth = oracle[fn]
        preds = {}
        for m, fnc in (("static-relate", lambda: predict_static(index, fn, tests)), ("grep", lambda: predict_grep(fn, tests)),
                       ("vector (lexical hashing fallback)", lambda: predict_vector(fsrc[fn], test_vecs))):
            t0 = time.perf_counter()
            preds[m] = fnc()
            runtime[m] += time.perf_counter() - t0
        rows.append({"function": fn, "oracle_tests": len(truth), **{m: preds[m] for m in METHODS}, "oracle": sorted(truth)})
    table = {}
    for m in METHODS:
        for label, kk in (("top-k", k), ("natural", None)):
            tp = pred_n = true_n = 0
            macro_p, macro_r, empty, missed = [], [], 0, 0
            for r in rows:
                a, b, c = prf(r[m], set(r["oracle"]), kk)
                tp, pred_n, true_n = tp + a, pred_n + b, true_n + c
                macro_p.append(a / b if b else 0.0)
                macro_r.append(a / c if c else 0.0)
                empty += 0 if r[m] else 1
                missed += c - a
            table[f"{m} @ {label}"] = {"functions": len(rows), "micro_precision": round(tp / pred_n, 3) if pred_n else None, "micro_recall": round(tp / true_n, 3) if true_n else None,
                                       "macro_precision": round(sum(macro_p) / len(macro_p), 3) if macro_p else None, "macro_recall": round(sum(macro_r) / len(macro_r), 3) if macro_r else None,
                                       "empty_predictions": empty, "held_out_misses": missed, "predicted_total": pred_n, "oracle_total": true_n,
                                       "mean_result_size": round(pred_n / len(rows), 2) if rows else None}
    wins = {"static-relate": 0, "grep": 0, "vector (lexical hashing fallback)": 0, "ties": 0}
    for r in rows:
        f1 = {}
        for m in METHODS:
            a, b, c = prf(r[m], set(r["oracle"]), k)
            f1[m] = (2 * a / (b + c)) if (b + c) else 0.0
        best = max(f1.values())
        winners = [m for m, v in f1.items() if v == best]
        wins["ties" if len(winners) > 1 else winners[0]] += 1
    return {"eligible_functions": len(funcs), "candidate_tests": len(tests), "k": k, "table": table, "runtime_seconds": {m: round(runtime[m], 3) for m in METHODS},
            "wins_by_f1_at_k": wins, "rows": rows}


# ---------------------------------------------------------------------------------------------- output
def write(out: Path, result: dict, meta: dict) -> None:
    out.mkdir(parents=True, exist_ok=True)
    (out / "retrieval-per-function.json").write_text(json.dumps({"meta": meta, "rows": result["rows"]}, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    with open(out / "retrieval-per-function.csv", "w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["function", "oracle_tests", *[f"{m}: predicted" for m in METHODS], *[f"{m}: hits@{result['k']}" for m in METHODS]])
        for r in result["rows"]:
            w.writerow([r["function"], r["oracle_tests"], *[len(r[m]) for m in METHODS], *[len(set(r[m][:result["k"]]) & set(r["oracle"])) for m in METHODS]])
    t = result["table"]
    lines = ["# Affected-test retrieval: results", "",
             f"Subject: {meta['subject']}. Eligible functions (at least one test executes them in the oracle): **{result['eligible_functions']}**; candidate tests: {result['candidate_tests']}; matched budget k = {result['k']}.",
             f"Oracle: {meta['oracle']}. Predictors never see it (guarded). `vector` is a lexical feature-hashing model, not a neural embedding.", "",
             "| predictor @ budget | micro precision | micro recall | macro precision | macro recall | empty predictions | held-out misses | mean result size |", "|---|---:|---:|---:|---:|---:|---:|---:|"]
    for name, x in t.items():
        lines.append(f"| {name} | {x['micro_precision']} | {x['micro_recall']} | {x['macro_precision']} | {x['macro_recall']} | {x['empty_predictions']} | {x['held_out_misses']} | {x['mean_result_size']} |")
    sizes = sorted(r["oracle_tests"] for r in result["rows"])
    if sizes:
        lines += ["", f"Oracle size per function (tests that execute it): mean {sum(sizes) / len(sizes):.1f}, median {sizes[len(sizes) // 2]}, max {sizes[-1]}. A budget of k = {result['k']} cannot reach full recall on a function with a larger oracle."]
    lines += ["", f"Runtime over all functions (seconds): {json.dumps(result['runtime_seconds'])}.",
              f"Per-function best F1 at k = {result['k']}: {json.dumps(result['wins_by_f1_at_k'])} (a tie means two or more predictors scored the same).", ""]
    if meta.get("notes"):
        lines += ["## Notes", ""] + [f"- {n}" for n in meta["notes"]] + [""]
    (out / "RESULTS.md").write_text("\n".join(lines), encoding="utf-8", newline="\n")


# ---------------------------------------------------------------------------------------------- smoke tier: the demo target, oracle = the guard recording's measured coverage
def smoke(out: Path) -> dict:
    from blackbox.store import open_store
    target = ROOT / "demo-target"
    graph = astgraph.build_code_graph(target, "ledger", improved=True)
    tests = collect_tests(target)
    conn = open_store(ROOT / "stores" / "demo-flight.rl", read_only=True)
    try:
        oracle = oracle_from_store(conn)
    finally:
        conn.close()
    index = impact.Index(target, "ledger")                      # NO store: the predictor is built without any coverage
    res = evaluate(target, graph, oracle, tests, index)
    write(out, res, {"subject": "demo-target (the guard demo's invoicing library), offline smoke tier", "oracle": "measured per-test coverage in stores/demo-flight.rl (COVERS), read only by the oracle code path",
                     "notes": ["Smoke tier only: a small, offline cohort that CI runs in seconds. It is not the HTTPX benchmark."]})
    return res


# ---------------------------------------------------------------------------------------------- full run: HTTPX at a pinned revision
def full(out: Path, workdir: Path) -> dict:
    cfg = json.loads(CFG.read_text(encoding="utf-8"))
    repo = workdir / "httpx"
    if not repo.exists():
        subprocess.run(["git", "clone", "--quiet", cfg["url"], str(repo)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "checkout", "--quiet", "--detach", cfg["sha"]], check=True, capture_output=True)
    venv = workdir / "venv"
    py = venv / ("Scripts" if sys.platform == "win32" else "bin") / ("python.exe" if sys.platform == "win32" else "python")
    if not py.exists():
        subprocess.run([sys.executable, "-m", "venv", str(venv)], check=True)
    if not (venv / ".deps-installed").exists():
        # the packages the tests import (not the docs and lint tooling in requirements.txt); the latest compatible versions, recorded in the notes
        subprocess.run([str(py), "-m", "pip", "install", "--quiet", "-e", ".[brotli,cli,http2,socks,zstd]", "chardet", "coverage", "cryptography", "pytest", "trio", "trustme", "uvicorn"],
                       cwd=repo, check=True, capture_output=True, timeout=1800)
        (venv / ".deps-installed").write_text("ok", encoding="utf-8")
    cov = workdir / "cov.json"
    if not cov.exists():
        rc = workdir / ".coveragerc"
        rc.write_text("[run]\ndynamic_context = test_function\nsource = httpx\n[json]\nshow_contexts = True\n", encoding="utf-8")
        subprocess.run([str(py), "-m", "coverage", "run", f"--rcfile={rc}", "--data-file", str(workdir / ".coverage"), "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests"], cwd=repo, capture_output=True, text=True, timeout=3600)
        subprocess.run([str(py), "-m", "coverage", "json", f"--rcfile={rc}", "--data-file", str(workdir / ".coverage"), "-o", str(cov)], cwd=repo, check=True, capture_output=True)
    freeze = subprocess.run([str(py), "-m", "pip", "freeze"], capture_output=True, text=True).stdout
    out.mkdir(parents=True, exist_ok=True)
    (out / "environment.txt").write_text(f"python {subprocess.run([str(py), '--version'], capture_output=True, text=True).stdout.strip()}\nrevision {cfg['sha']}\n{freeze}", encoding="utf-8", newline="\n")
    graph = astgraph.build_code_graph(repo, cfg["package"], improved=True)
    tests = collect_tests(repo)
    oracle = oracle_from_coverage(cov, repo, graph, tests)
    index = impact.Index(repo, cfg["package"])
    res = evaluate(repo, graph, oracle, tests, index)
    write(out, res, {"subject": f"{cfg['url']} at {cfg['sha'][:10]} ({cfg['license']})", "oracle": "coverage.py per-line contexts (dynamic_context = test_function) over the full test run, mapped to functions",
                     "notes": cfg.get("notes", [])})
    return res


def main(out: Path | None, is_smoke: bool, args) -> int:
    if is_smoke:
        out = out or ROOT / "evals" / "retrieval" / "smoke"
        res = smoke(out)
        print((out / "RESULTS.md").read_text(encoding="utf-8"))
        return 0 if res["eligible_functions"] else 1
    out = out or ROOT / "evals" / "retrieval" / "results"
    work = Path(args.workdir) if getattr(args, "workdir", None) else Path(tempfile.mkdtemp(prefix="bbx-retrieval-"))
    try:
        res = full(out, work)
    finally:
        if not getattr(args, "workdir", None):
            shutil.rmtree(work, ignore_errors=True)
    print((out / "RESULTS.md").read_text(encoding="utf-8"))
    return 0 if res["eligible_functions"] else 1
