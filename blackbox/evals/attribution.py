"""Evaluation 1: lost-change attribution.

Question: given an ordered edit log, which writes lost another agent's change? Ground truth is a hand label per write (evals/attribution/cases.json,
frozen by hash before any result was computed) cross-checked by an independent oracle: the file state right after the write is written to disk and
executed by pytest against assertions about the other agent's change. The oracle never sees the method under test.

Methods, all given the same event documents:
    blackbox         the three-part verdict of blackbox/trace/hazards.py (freshness, effect at the write, end state), with abstention
    stale-order      "every stale write lost the intervening edit": a write built on an outdated read is a loss. It abstains only when the read or base is missing.
    chronological    a flat log: whenever another agent wrote the file earlier, the later write clobbered it. Never abstains.

Predictions: `loss`, `no-loss` or `abstain`. Truth: `loss` (lost or partial), `no-loss` (none or preserved), `unknown` (missing evidence or genuinely ambiguous
text: the right answer is to abstain). Every count below is a count of writes, with the denominators in the table.
"""
from __future__ import annotations

import csv
import hashlib
import json
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CASES = ROOT / "evals" / "attribution" / "cases.json"
FROZEN = ROOT / "evals" / "attribution" / "FROZEN.json"
METHODS = ["blackbox", "stale-order", "chronological"]
TRUTH = {"lost": "loss", "partial": "loss", "none": "no-loss", "preserved": "no-loss", "unknown": "unknown", "ambiguous": "unknown"}
VERDICT = {"lost_update": "loss", "partial_lost_update": "loss", "clean": "no-loss", "stale_read_preserved": "no-loss", "stale_read_unaffected": "no-loss",
           "removal_after_fresh_read": "no-loss", "unassessable": "abstain"}


def load_cases(path: Path = CASES, frozen: Path = FROZEN) -> list[dict]:
    text = path.read_text(encoding="utf-8")
    if frozen.exists() and hashlib.sha256(text.encode("utf-8")).hexdigest() != json.loads(frozen.read_text(encoding="utf-8"))["cases_sha256"]:
        raise SystemExit("cases.json does not match FROZEN.json: the labels were changed after being frozen. Regenerate them deliberately and say why.")
    return json.loads(text)["cases"]


def fixture_group() -> list[dict]:
    """The scripted capture fixture as a separate, labelled group. Labels written by hand from reading examples/capture/fixture-bundle."""
    from blackbox import capture
    bundle = ROOT / "examples" / "capture" / "fixture-bundle" / "capture.jsonl"
    if not bundle.exists():
        return []
    doc = capture.to_edits(capture.read_log(bundle))
    labels = {3: "none", 4: "lost", 7: "none", 8: "preserved", 9: "unknown", 11: "unknown"}
    return [{"id": "fixture-capture", "group": "fixture-capture (scripted sessions; not a real model session)", "title": "the committed fixture bundle",
             "initial_files": doc["initial_files"], "events": doc["events"], "labels": {str(k): v for k, v in labels.items()}, "oracle": None}]


# (trial, condition) -> {event number in the capture adapter's ordered document: label}. Read from trial-shared-file/guard-off: event 5 is agent-b's write of ledger/money.py (base v0, head v1).
REAL_LOST = {("trial-shared-file", "guard-off"): {5: "lost"}, ("live-trial-ab99723", "guard-off"): {5: "lost"}}


def real_group() -> list[dict]:
    """Writes of the REAL Claude Code sessions recorded through the instrumented tool (evals/milestone/*). Labels are by reading the diffs and executing the requested-change checks
    (milestone.INTENTS) on the landed tree: every write is `none` except TWO, the second write to ledger/money.py in trial-shared-file/guard-off and in live-trial-ab99723/guard-off, which replaced agent-a's version
    from a base read before it (agent-a's thousands separator is absent from the landed tree: `lost`). That label was written after the verdict had been seen, and the group
    holds two positives (one collision seen in two trials) in 21 writes, so it shows false accusations and two detections, not a detection rate."""
    from blackbox import capture
    out = []
    for results in sorted((ROOT / "evals" / "milestone").glob("*/results.json")):
        trial = results.parent
        for cond in sorted(json.loads(results.read_text(encoding="utf-8"))["conditions"]):
            log = capture.read_log(trial / cond / "capture.jsonl")
            doc = capture.to_edits(log)
            labels = {str(i): "none" for i, e in enumerate(doc["events"], 1) if e["kind"] == "write"}
            labels.update({str(i): v for i, v in REAL_LOST.get((trial.name, cond), {}).items()})
            out.append({"id": f"real-{trial.name}-{cond}", "group": "real-capture (Claude Code sessions through the instrumented tool)", "title": f"{trial.name} / {cond}",
                        "initial_files": doc["initial_files"], "events": doc["events"], "labels": labels, "oracle": None})
    return out


# ---------------------------------------------------------------------------------------------- independent oracle
def state_after(case: dict, seq: int) -> dict[str, str]:
    files = dict(case["initial_files"])
    for i, e in enumerate(case["events"], 1):
        if e["kind"] == "write":
            files[e["path"]] = e["content"]
        if i == seq:
            break
    return files


def run_oracles(cases: list[dict]) -> dict[tuple[str, int], bool]:
    """pytest, in a temp directory, on the files as they stood right after each labelled write. True = the other agent's change is intact."""
    out: dict[tuple[str, int], bool] = {}
    with tempfile.TemporaryDirectory(prefix="bbx-oracle-") as tmp:
        tdir = Path(tmp)
        names = {}
        for c in cases:
            o = c.get("oracle")
            if not o:
                continue
            files = state_after(c, o["after_write"])
            name = f"test_{c['id'].replace('-', '_')}.py"
            text = files.get(o["path"], "")
            body = "".join("    " + ln + "\n" for ln in (o.get("code") or "pass").splitlines())
            (tdir / name).write_text(
                f"TEXT = {text!r}\nLINES = TEXT.splitlines()\n\n\ndef test_the_other_agents_change_is_intact():\n"
                f"    for s in {o['must_contain']!r}:\n        assert s in LINES, s\n"
                f"    for s in {o['must_not_contain']!r}:\n        assert s not in LINES, s\n{body}", encoding="utf-8")
            names[f"test_{c['id'].replace('-', '_')}.py::test_the_other_agents_change_is_intact"] = (c["id"], o["after_write"])
        junit = tdir / "j.xml"
        subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", f"--junitxml={junit}", str(tdir)], capture_output=True, text=True, cwd=tdir)
        from blackbox.capture import parse_junit
        for nodeid, res in parse_junit(junit).items():
            key = nodeid.split("/")[-1]
            if key in names:
                out[names[key]] = res == "pass"
    return out


# ---------------------------------------------------------------------------------------------- methods
def predict_blackbox(cases: list[dict]) -> dict[str, dict[int, str]]:
    from blackbox.store import open_store
    from blackbox.trace import hazards
    from blackbox.trace.ingest import import_document
    preds: dict[str, dict[int, str]] = {m: {} for m in ("blackbox", "stale-order")}
    with tempfile.TemporaryDirectory(prefix="bbx-eval-") as tmp:
        store = Path(tmp) / "e.rl"
        for c in cases:
            doc = {"format": "blackbox-edits/1", "initial_files": c["initial_files"], "events": c["events"]}
            import_document(doc, c["id"], store)
        conn = open_store(store, read_only=True)
        try:
            for c in cases:
                found = hazards.find(conn, c["id"])
                for a in found["assessments"]:
                    preds["blackbox"].setdefault(c["id"], {})[a["write_seq"]] = VERDICT[a["verdict"]]
                    fresh = a["freshness"]
                    others = [i for i in a["intervening"] if not i["own"]]
                    preds["stale-order"].setdefault(c["id"], {})[a["write_seq"]] = ("abstain" if fresh == "insufficient" else "loss" if fresh == "outdated" and others else "no-loss")
        finally:
            conn.close()
    return preds


def predict_chronological(case: dict) -> dict[int, str]:
    out: dict[int, str] = {}
    writers: dict[str, list[str]] = {}
    for i, e in enumerate(case["events"], 1):
        if e["kind"] != "write":
            continue
        earlier = writers.setdefault(e["path"], [])
        out[i] = "loss" if any(a != e["agent"] for a in earlier) else "no-loss"
        earlier.append(e["agent"])
    return out


# ---------------------------------------------------------------------------------------------- metrics
def metrics(pairs: list[tuple[str, str]]) -> dict:
    """pairs of (truth, prediction). The definitions here are the ones the table uses; tests/evals pin them on a hand-computed example."""
    c = Counter(pairs)
    tp, fn, fp, tn = c[("loss", "loss")], c[("loss", "no-loss")], c[("no-loss", "loss")], c[("no-loss", "no-loss")]
    ab_loss, ab_clean = c[("loss", "abstain")], c[("no-loss", "abstain")]
    good_ab, unsupported = c[("unknown", "abstain")], c[("unknown", "loss")] + c[("unknown", "no-loss")]
    n = len(pairs)
    abstentions = ab_loss + ab_clean + good_ab
    return {"n": n, "tp": tp, "fp_false_accusations": fp, "fn_missed_loss": fn, "tn_verified_negatives": tn, "abstained_on_real_loss": ab_loss,
            "abstained_on_no_loss": ab_clean, "correct_abstentions": good_ab, "unsupported_verdicts": unsupported,
            "abstention_rate": round(abstentions / n, 3) if n else None,
            "precision": round(tp / (tp + fp), 3) if tp + fp else None,
            "recall_decided": round(tp / (tp + fn), 3) if tp + fn else None,
            "recall_overall": round(tp / (tp + fn + ab_loss), 3) if tp + fn + ab_loss else None,
            "errors": fp + fn + unsupported}


def evaluate(cases: list[dict]) -> dict:
    preds = predict_blackbox(cases)
    preds["chronological"] = {c["id"]: predict_chronological(c) for c in cases}
    oracles = run_oracles(cases)
    rows = []
    for c in cases:
        for seq, label in sorted(c["labels"].items(), key=lambda kv: int(kv[0])):
            row = {"case": c["id"], "group": c["group"], "write": int(seq), "label": label, "truth": TRUTH[label]}
            for m in METHODS:
                row[m] = preds[m].get(c["id"], {}).get(int(seq), "abstain")
            o = oracles.get((c["id"], int(seq)))
            row["oracle_change_intact"] = o
            row["oracle_agrees"] = None if o is None else (o == (TRUTH[label] == "no-loss"))
            rows.append(row)
    groups = sorted({r["group"] for r in rows})
    table = {}
    for g in ["ALL", *groups]:
        sel = [r for r in rows if g == "ALL" or r["group"] == g]
        table[g] = {m: metrics([(r["truth"], r[m]) for r in sel]) for m in METHODS}
    return {"rows": rows, "table": table, "groups": groups, "labels": Counter(r["label"] for r in rows),
            "oracle": {"checked": sum(r["oracle_agrees"] is not None for r in rows), "agree": sum(bool(r["oracle_agrees"]) for r in rows)}}


def render(result: dict) -> str:
    out = ["# Lost-change attribution: results", "",
           f"{len(result['rows'])} labelled writes. Labels frozen by hash before any result (evals/attribution/FROZEN.json). "
           f"The independent oracle (pytest on the file state after each write) agrees with the hand label on {result['oracle']['agree']} of {result['oracle']['checked']} checked writes.", ""]
    for g in ["ALL", *result["groups"]]:
        n = result["table"][g]["blackbox"]["n"]
        out += [f"## {g} (n = {n} writes)", "", "| method | TP | false accusations (FP) | missed loss (FN) | verified negatives (TN) | abstained on a real loss | abstained on no-loss | correct abstentions | unsupported verdicts | abstention rate | errors |",
                "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
        for m in METHODS:
            x = result["table"][g][m]
            out.append(f"| {m} | {x['tp']} | {x['fp_false_accusations']} | {x['fn_missed_loss']} | {x['tn_verified_negatives']} | {x['abstained_on_real_loss']} | {x['abstained_on_no_loss']} | "
                       f"{x['correct_abstentions']} | {x['unsupported_verdicts']} | {x['abstention_rate']} | {x['errors']} |")
        out.append("")
    real = [r for r in result["rows"] if r["group"].startswith("real-capture")]
    fa = lambda m: sum(r[m] == "loss" and r["truth"] == "no-loss" for r in real)  # noqa: E731
    hit = lambda m: sum(r[m] == "loss" and r["truth"] == "loss" for r in real)  # noqa: E731
    lost = sum(r["truth"] == "loss" for r in real)
    out += ["## Real captures", "", (f"{len(real)} writes from real Claude Code sessions recorded through the instrumented tool (evals/milestone), labelled by reading the diffs and running the requested-change checks. "
            f"{lost} write{'s' if lost != 1 else ''} lost another agent's change (the same collision in two separate four-session trials; labels written after the verdict was seen); the rest lost nothing. Detections: blackbox {hit('blackbox')}, stale-order {hit('stale-order')}, chronological {hit('chronological')}. "
            f"False accusations: blackbox {fa('blackbox')}, stale-order {fa('stale-order')}, chronological {fa('chronological')}. Two positives are not a detection rate, and the simple order rules find them too." if real else "0 writes: no live session has been recorded."), "", "## Cases where a simpler method ties or wins", ""]
    ties = [r for r in result["rows"] if r["truth"] != "unknown" and r["blackbox"] != r["truth"] and (r["stale-order"] == r["truth"] or r["chronological"] == r["truth"])]
    wins = [r for r in result["rows"] if r["truth"] == "loss" and r["blackbox"] == "loss" and r["stale-order"] == "loss" and r["chronological"] == "loss"]
    out.append(f"- All three methods find the loss in {len(wins)} writes: on an outdated read that really dropped the change, the simple order rule is as good.")
    for r in ties:
        out.append(f"- `{r['case']}` write #{r['write']} (label {r['label']}): blackbox said {r['blackbox']}, but a simpler method got it right.")
    if not ties:
        out.append("- No write where blackbox is wrong and a simpler method is right.")
    out += ["", "## Errors of the blackbox method, side by side with its correct abstentions", "", "| case | write | label | blackbox | stale-order | chronological |", "|---|---:|---|---|---|---|"]
    for r in result["rows"]:
        if r["blackbox"] == "abstain" or (r["truth"] != "unknown" and r["blackbox"] != r["truth"]) or (r["truth"] == "unknown" and r["blackbox"] != "abstain"):
            kind = "correct abstention" if r["truth"] == "unknown" and r["blackbox"] == "abstain" else "abstained, but a verdict was possible" if r["blackbox"] == "abstain" else "ERROR"
            out.append(f"| {r['case']} | {r['write']} | {r['label']} | {r['blackbox']} ({kind}) | {r['stale-order']} | {r['chronological']} |")
    return "\n".join(out) + "\n"


def run(out_dir: Path) -> dict:
    cases = load_cases() + fixture_group() + real_group()
    result = evaluate(cases)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "attribution-per-write.json").write_text(json.dumps(result["rows"], indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    with open(out_dir / "attribution-per-write.csv", "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(result["rows"][0]))
        w.writeheader()
        w.writerows(result["rows"])
    (out_dir / "attribution-table.json").write_text(json.dumps({"table": result["table"], "oracle": result["oracle"], "labels": dict(result["labels"])}, indent=1) + "\n", encoding="utf-8", newline="\n")
    (out_dir / "RESULTS.md").write_text(render(result), encoding="utf-8", newline="\n")
    return result
