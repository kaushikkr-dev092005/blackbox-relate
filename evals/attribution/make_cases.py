"""Generate the frozen case set for the lost-change attribution evaluation.

The LABELS here are written by hand from reading each diff (what the second writer's bytes did to the first writer's change); they do not come
from any code under test. Each case also carries an ORACLE: assertions about the file state right after the labelled write, executed
independently by pytest in `blackbox.evals.attribution` (a labelled loss must make its oracle fail, a labelled keep must make it pass).

Run once, then commit cases.json and its hash in FROZEN.json. The evaluation refuses to run if cases.json no longer matches FROZEN.json, so labels
cannot be tuned after seeing results. Real captures are a separate group; there are none yet (see docs/CAPTURE.md).

    python evals/attribution/make_cases.py
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
P = "server.conf"


def R(agent, v, path=P):
    return {"kind": "read", "agent": agent, "path": path, "observed_version": v}


def W(agent, read_seq, base, content, path=P):
    e = {"kind": "write", "agent": agent, "path": path, "content": content}
    if read_seq is not None:
        e["read_seq"] = read_seq
    if base is not None:
        e["base_version"] = base
    return e


CASES: list[dict] = []


def case(cid, group, title, files, events, labels, oracle=None):
    CASES.append({"id": cid, "group": group, "title": title, "initial_files": files, "events": events, "labels": {str(k): v for k, v in labels.items()}, "oracle": oracle})


def oracle(seq, path, contain=(), absent=(), code=""):
    """`code` (optional) is Python run with TEXT bound to the file text; it must raise if the other agent's change is not intact."""
    return {"after_write": seq, "path": path, "must_contain": list(contain), "must_not_contain": list(absent), "code": code}


BASE = "workers=2\nlogging=info\nport=80\n"
S = "synthetic"

# --- fresh reads: nothing intervened, so nothing can be lost to a stale base
for i, (new, extra) in enumerate([("workers=4\nlogging=info\nport=80\n", "debug=1\n"), ("workers=2\nlogging=debug\nport=80\n", "x=1\n"), ("workers=2\nlogging=info\nport=8080\n", "y=2\n")], 1):
    case(f"fresh-{i}", S, "fresh read after the other agent's edit, change kept", {P: BASE},
         [R("ops", 0), W("ops", 1, 0, new), R("rel", 1), W("rel", 3, 1, new + extra)], {4: "none"},
         oracle(4, P, contain=[l for l in new.splitlines() if l not in BASE.splitlines()]))

# --- old read, the other agent's change is kept
kept = [("value", "workers=4\nlogging=info\nport=80\n", "workers=4\nlogging=info\nport=80\nbind=0\n", ["workers=4"]),
        ("added line", "workers=2\nlogging=info\nport=80\ncache=1\n", "workers=2\nlogging=info\nport=80\ncache=1\nbind=0\n", ["cache=1"]),
        ("deleted line", "workers=2\nport=80\n", "workers=2\nport=80\nbind=0\n", []),
        ("two hunks", "workers=4\nlogging=debug\nport=80\n", "workers=4\nlogging=debug\nport=80\nbind=0\n", ["workers=4", "logging=debug"])]
for i, (what, theirs, mine, contain) in enumerate(kept, 1):
    absent = ["logging=info"] if what == "deleted line" else []
    case(f"stale-kept-{i}", S, f"old read, {what} kept", {P: BASE}, [R("rel", 0), R("ops", 0), W("ops", 2, 0, theirs), W("rel", 1, 0, mine)], {4: "preserved"},
         oracle(4, P, contain=contain, absent=absent))

# --- old read, the other agent's change is removed (a lost update)
lost = [("value reverted", "workers=4\nlogging=info\nport=80\n", "workers=2\nlogging=info\nport=80\nbind=0\n", ["workers=4"], ["workers=2"]),
        ("added line dropped", "workers=2\nlogging=info\nport=80\ncache=1\n", "workers=2\nlogging=info\nport=80\nbind=0\n", ["cache=1"], []),
        ("deleted line re-added", "workers=2\nport=80\n", "workers=2\nlogging=info\nport=80\nbind=0\n", [], ["logging=info"]),
        ("same line, both edited", "workers=4\nlogging=info\nport=80\n", "workers=8\nlogging=info\nport=80\n", ["workers=4"], []),
        ("whole file replaced", "workers=4\nlogging=debug\nport=80\n", "replaced=1\n", ["workers=4"], [])]
for i, (what, theirs, mine, contain, absent) in enumerate(lost, 1):
    case(f"stale-lost-{i}", S, f"old read, {what}", {P: BASE}, [R("rel", 0), R("ops", 0), W("ops", 2, 0, theirs), W("rel", 1, 0, mine)], {4: "lost"},
         oracle(4, P, contain=contain, absent=absent))

# --- partial loss of a multi-part edit
partial = [("one of two lines", "workers=4\nlogging=debug\nport=80\n", "workers=4\nlogging=info\nport=80\nbind=0\n", ["workers=4", "logging=debug"]),
           ("added two lines, one kept", "workers=2\nlogging=info\nport=80\ncache=1\nttl=5\n", "workers=2\nlogging=info\nport=80\ncache=1\nbind=0\n", ["cache=1", "ttl=5"]),
           ("edit plus deletion", "workers=4\nport=80\n", "workers=4\nlogging=info\nport=80\n", ["workers=4"])]
for i, (what, theirs, mine, contain) in enumerate(partial, 1):
    absent = ["logging=info"] if what == "edit plus deletion" else []
    case(f"stale-partial-{i}", S, f"old read, partial loss: {what}", {P: BASE}, [R("rel", 0), R("ops", 0), W("ops", 2, 0, theirs), W("rel", 1, 0, mine)], {4: "partial"},
         oracle(4, P, contain=contain, absent=absent))

# --- missing evidence: the loss may be real, but the log cannot establish it
nobase = W("rel", 1, None, "workers=2\nlogging=info\nport=80\nbind=0\n")
noread = W("rel", None, 0, "workers=2\nlogging=info\nport=80\nbind=0\n")
nothing = W("rel", None, None, "workers=2\nlogging=info\nport=80\nbind=0\n")
for cid, w, title in (("missing-base", nobase, "no declared base"), ("missing-read", noread, "no read reference"), ("missing-both", nothing, "neither base nor read")):
    case(cid, S, f"missing evidence: {title} (the bytes do drop the other change)", {P: BASE},
         [R("rel", 0), R("ops", 0), W("ops", 2, 0, "workers=4\nlogging=info\nport=80\n"), w], {4: "unknown"})

# --- two intermediate writers, judged individually
case("two-writers-one-lost", S, "two intermediate writers: ops kept, ben dropped", {P: BASE},
     [R("rel", 0), R("ops", 0), W("ops", 2, 0, "workers=4\nlogging=info\nport=80\n"), R("ben", 1), W("ben", 4, 1, "workers=4\nlogging=info\nport=80\ntimeout=30\n"),
      W("rel", 1, 0, "workers=4\nlogging=info\nport=80\nbind=0\n")], {6: "partial"}, oracle(6, P, contain=["workers=4", "timeout=30"]))
case("two-writers-both-kept", S, "two intermediate writers, both kept", {P: BASE},
     [R("rel", 0), R("ops", 0), W("ops", 2, 0, "workers=4\nlogging=info\nport=80\n"), R("ben", 1), W("ben", 4, 1, "workers=4\nlogging=info\nport=80\ntimeout=30\n"),
      W("rel", 1, 0, "workers=4\nlogging=info\nport=80\ntimeout=30\nbind=0\n")], {6: "preserved"}, oracle(6, P, contain=["workers=4", "timeout=30"]))
case("two-writers-both-lost", S, "two intermediate writers, both dropped", {P: BASE},
     [R("rel", 0), R("ops", 0), W("ops", 2, 0, "workers=4\nlogging=info\nport=80\n"), R("ben", 1), W("ben", 4, 1, "workers=4\nlogging=info\nport=80\ntimeout=30\n"),
      W("rel", 1, 0, "workers=2\nlogging=info\nport=80\nbind=0\n")], {6: "lost"}, oracle(6, P, contain=["workers=4", "timeout=30"]))

# --- the historical loss is later restored: the loss still happened at the labelled write
for i, restored in enumerate(["workers=4\nlogging=info\nport=80\nbind=0\n", "workers=4\nlogging=info\nport=80\nbind=0\nextra=1\n"], 1):
    case(f"lost-then-restored-{i}", S, "loss at the write, restored by a later edit", {P: BASE},
         [R("rel", 0), R("ops", 0), W("ops", 2, 0, "workers=4\nlogging=info\nport=80\n"), W("rel", 1, 0, "workers=2\nlogging=info\nport=80\nbind=0\n"), R("ops", 2), W("ops", 5, 2, restored)],
         {4: "lost", 6: "none"}, oracle(4, P, contain=["workers=4"]))

# --- a deliberate rollback by someone who had just read the change: removal, but not a lost update
for i, rolled in enumerate(["workers=2\nlogging=info\nport=80\n", "workers=2\nlogging=info\nport=80\nbind=0\n"], 1):
    case(f"rollback-fresh-{i}", S, "rollback after a fresh read", {P: BASE},
         [R("ops", 0), W("ops", 1, 0, "workers=4\nlogging=info\nport=80\n"), R("rel", 1), W("rel", 3, 1, rolled)], {4: "none"})

# --- concurrent edits to different files
for i in (1, 2):
    case(f"different-files-{i}", S, "concurrent edits to different files", {"a.conf": "x=1\n", "b.conf": "y=1\n"},
         [R("one", 0, "a.conf"), R("two", 0, "b.conf"), W("two", 2, 0, "y=2\n", "b.conf"), W("one", 1, 0, "x=2\n" if i == 1 else "x=1\nz=3\n", "a.conf")], {3: "none", 4: "none"})

# --- ambiguous repeated text: a human cannot say which copy of the line was the change
case("ambiguous-repeated-1", S, "the added line already appears elsewhere", {P: "flag=on\nname=a\n"},
     [R("rel", 0), R("ops", 0), W("ops", 2, 0, "flag=on\nname=a\nflag=on\n"), W("rel", 1, 0, "flag=on\nname=a\nport=1\n")], {4: "ambiguous"})
case("ambiguous-repeated-2", S, "blank-line-only change", {P: "a=1\n\nb=2\n"},
     [R("rel", 0), R("ops", 0), W("ops", 2, 0, "a=1\n\n\nb=2\n"), W("rel", 1, 0, "a=1\n\nb=2\nc=3\n")], {4: "ambiguous"})
case("ambiguous-repeated-3", S, "the deleted line text exists elsewhere", {P: "x=1\nx=1\ny=2\n"},
     [R("rel", 0), R("ops", 0), W("ops", 2, 0, "x=1\ny=2\n"), W("rel", 1, 0, "x=1\nx=1\ny=2\nz=3\n")], {4: "ambiguous"})

# --- hard cases the content rule does NOT get right (added after the first run, labelled the same way; disclosed in RESULTS.md)
H = "synthetic-hard"
case("hard-reformatted", H, "the change is kept but reformatted (`workers = 4`): text differs, meaning does not", {P: BASE},
     [R("rel", 0), R("ops", 0), W("ops", 2, 0, "workers=4\nlogging=info\nport=80\n"), W("rel", 1, 0, "workers = 4\nlogging=info\nport=80\nbind=0\n")], {4: "preserved"},
     oracle(4, P, contain=["workers = 4"]))
case("hard-requoted", H, "the change is kept but requoted", {P: BASE},
     [R("rel", 0), R("ops", 0), W("ops", 2, 0, "workers=2\nlogging=debug\nport=80\n"), W("rel", 1, 0, "workers=2\nlogging=\"debug\"\nport=80\nbind=0\n")], {4: "preserved"},
     oracle(4, P, contain=["logging=\"debug\""]))
case("hard-moved-section", H, "the line survives but under a different section: the change is lost from where it mattered", {P: "[a]\n\n[b]\ny=1\n"},
     [R("rel", 0), R("ops", 0), W("ops", 2, 0, "[a]\nx=1\n\n[b]\ny=1\n"), W("rel", 1, 0, "[a]\n\n[b]\ny=1\nx=1\n")], {4: "lost"},
     oracle(4, P, code="import configparser\ncp = configparser.ConfigParser()\ncp.read_string(TEXT)\nassert cp['a']['x'] == '1'"))
doc = {"format": "blackbox-attribution-cases/1", "labelled_by": "hand, from reading each diff, before any result was computed", "cases": CASES}
text = json.dumps(doc, indent=1, ensure_ascii=False, sort_keys=True) + "\n"
(HERE / "cases.json").write_text(text, encoding="utf-8", newline="\n")
(HERE / "FROZEN.json").write_text(json.dumps({"cases_sha256": hashlib.sha256(text.encode()).hexdigest(), "cases": len(CASES),
                                                "note": "labels and splits are frozen: change cases.json only by regenerating this file and recording why"}, indent=1) + "\n", encoding="utf-8", newline="\n")
print(f"{len(CASES)} cases, {sum(len(c['labels']) for c in CASES)} labelled writes")
