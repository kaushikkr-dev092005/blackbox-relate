"""What did a write do to the changes that landed between its base and its result?

A write can be judged on three independent questions. They are answered separately because each needs different evidence
and because a conclusion drawn from one alone is the mistake this module exists to prevent (a stale read is a fact about
ORDER; whether anything was lost is a fact about CONTENT).

1. freshness  `current | outdated | insufficient`. Is the version the agent observed, and cites as its base, the head
              immediately before the write? Needs the observed read, the declared base, and the head. Missing or
              contradictory evidence is `insufficient`; it is never guessed.
2. effect     `preserved | removed | partial | indeterminate`. For each version written between the cited base and the head
              (the "intervening" versions), every changed hunk is checked against the resulting bytes. Lines the change
              added must still be present; lines the change deleted must still be absent. Only lines that identify the
              change unambiguously are used: blank lines and lines whose text occurs more than once are skipped, and a hunk
              with no usable line is `indeterminate`. Removal is a CONTENT fact. Whether it was deliberate is not knowable
              here, so nothing in this module says "intentional" or "accidental".
3. end state  `preserved | still missing | restored | partially restored | unknown`. Is the affected portion present in the
              final version of the file? The historical effect stays visible when a later edit restores the content.

`verdict` combines them: only an OUTDATED read with a supported REMOVED or PARTIAL effect is a lost update.
"""
from __future__ import annotations

from collections import Counter
from difflib import SequenceMatcher

ALGO = "assess/2"

# verdicts
LOST, PARTIAL_LOST = "lost_update", "partial_lost_update"
STALE_KEPT, STALE_UNAFFECTED = "stale_read_preserved", "stale_read_unaffected"
FRESH_REMOVAL, CLEAN, UNASSESSABLE = "removal_after_fresh_read", "clean", "unassessable"
SUPPORTED_LOSS = (LOST, PARTIAL_LOST)


def to_lines(text: str) -> list[str]:
    t = text.replace("\r\n", "\n").replace("\r", "\n")
    if t.endswith("\n"):
        t = t[:-1]
    return t.split("\n") if t else []


def hunks(before: str, after: str) -> list[dict]:
    """Changed regions between two texts, line based. Each is {deleted: [...], added: [...]}."""
    a, b = to_lines(before), to_lines(after)
    out = []
    for tag, i1, i2, j1, j2 in SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag != "equal":
            out.append({"deleted": a[i1:i2], "added": b[j1:j2], "at_line": j1 + 1})
    return out


def _informative(lines: list[str]) -> list[str]:
    return [x for x in lines if x.strip()]


def judge_hunk(h: dict, head: Counter, result: Counter) -> dict:
    """Check one hunk of an intervening change against the content the write produced (`result`), given the head it replaced.

    kept / dropped / skipped hold (kind, line) pairs; kind is `added` (the change put this line in) or `deleted` (the change took it out).
    """
    kept, dropped, skipped, gone = [], [], [], []
    for line in _informative(h["added"]):
        if head[line] == 0:
            gone.append(["added", line])     # not in the head: a later intervening change already took it out; not this write's doing
        elif head[line] > 1:
            skipped.append(["added", line])  # repeated text cannot be located
        else:
            (kept if result[line] >= 1 else dropped).append(["added", line])
    for line in _informative(h["deleted"]):
        if head[line] >= 1:
            skipped.append(["deleted", line])  # the text exists in the head again; the deletion cannot be tracked by text
        else:
            (dropped if result[line] >= 1 else kept).append(["deleted", line])
    if dropped and kept:
        effect = "partial"
    elif dropped:
        effect = "removed"
    elif kept:
        effect = "preserved"
    elif gone and not skipped:
        effect = "absent_at_head"
    else:
        effect = "indeterminate"
    return {"effect": effect, "kept": kept, "dropped": dropped, "skipped": skipped, "absent_at_head": gone,
            "at_line": h["at_line"], "added": h["added"], "deleted": h["deleted"]}


def _combine(effects: list[str]) -> str:
    """Aggregate hunk (or version) effects. `absent_at_head` units are not this write's responsibility and are ignored."""
    es = [e for e in effects if e != "absent_at_head"]
    if not es:
        return "absent_at_head" if effects else "indeterminate"
    removed = [e for e in es if e in ("removed", "partial")]
    if removed:
        return "removed" if all(e == "removed" for e in es) else "partial"
    return "preserved" if all(e == "preserved" for e in es) else "indeterminate"


def _holds(fin: Counter, pairs: list) -> list[bool]:
    return [fin[line] >= 1 if kind == "added" else fin[line] == 0 for kind, line in pairs]


def end_state(judged: list[dict], final: str | None) -> str:
    """Is the portion that mattered present in the final version? Judges only lines the write-time check could place."""
    if final is None:
        return "unknown"
    fin = Counter(to_lines(final))
    lost = [p for j in judged for p in j["dropped"]]
    if lost:
        back = _holds(fin, lost)
        return "restored" if all(back) else ("still missing" if not any(back) else "partially restored")
    kept = [p for j in judged for p in j["kept"]]
    if not kept:
        return "unknown"
    return "preserved" if all(_holds(fin, kept)) else "still missing"


def judge_change(before: str | None, after: str | None, head: str | None, result: str | None, final: str | None) -> dict:
    """The effect of a write (`result`, replacing `head`) on ONE earlier change (`before` -> `after`)."""
    if None in (before, after, head, result):
        return {"effect": "indeterminate", "end_state": "unknown", "hunks": [], "reason": "a file snapshot is missing"}
    hs = hunks(before, after)
    if not hs:
        return {"effect": "indeterminate", "end_state": "unknown", "hunks": [], "reason": "the change does not alter the text"}
    hc, rc = Counter(to_lines(head)), Counter(to_lines(result))
    judged = [judge_hunk(h, hc, rc) for h in hs]
    effect = _combine([j["effect"] for j in judged])
    return {"effect": effect, "end_state": end_state(judged, final) if effect != "absent_at_head" else "unknown",
            "hunks": judged, "reason": ""}


def assess_write(write: dict, versions: dict[int, dict], final_no: int, read: dict | None, declared_base: bool = False) -> dict:
    """Assess one write. `versions` maps version_no -> {content, writer, writer_seq, id} for the write's file.

    write: {seq, agent, path, out_no, base_no}; read: {seq, observed_no} or None (the agent's cited read). `declared_base`: the trace\n    format carries an explicit write base (imported edit logs), so a write without one is insufficient evidence; otherwise the base is\n    the version the cited read observed (scripted runs declare their inputs as data flow).
    """
    head_no = write["out_no"] - 1
    observed = read["observed_no"] if read else None
    base = write.get("base_no") if write.get("base_no") is not None else observed
    a = {"write_seq": write["seq"], "writer": write["agent"], "path": write["path"], "result_version": write["out_no"],
         "head_version": head_no, "base_version": base, "observed_version": observed, "read_seq": read["seq"] if read else None,
         "algo": ALGO, "intervening": [], "reasons": []}
    if observed is None:
        a["reasons"].append("the agent's read of this file is not recorded")
    if write.get("base_no") is None and (read is None or declared_base):
        a["reasons"].append("the version the write was based on is not recorded")
    if observed is not None and write.get("base_no") is not None and observed != write["base_no"]:
        a["reasons"].append(f"the read observed v{observed} but the write cites base v{write['base_no']}")
    if a["reasons"]:
        a.update(freshness="insufficient", effect=None, end_state=None, verdict=UNASSESSABLE)
        return a
    a["freshness"] = "current" if base == head_no else "outdated"
    result = versions[write["out_no"]]["content"]
    final = versions[final_no]["content"]
    head = versions[head_no]["content"] if head_no in versions else None
    if a["freshness"] == "current":
        nos = [head_no] if head_no >= 1 else []     # the change the writer could see: the last one
    else:
        nos = list(range(base + 1, head_no + 1))
    for n in nos:
        v = versions[n]
        if v["writer"] == write["agent"]:
            a["intervening"].append({"version": n, "event": v["writer_seq"], "agent": v["writer"], "own": True,
                                     "effect": "own_change", "end_state": None, "hunks": []})
            continue
        j = judge_change(versions[n - 1]["content"], v["content"], head, result, final)
        a["intervening"].append({"version": n, "event": v["writer_seq"], "agent": v["writer"], "own": False, **j})
    others = [i for i in a["intervening"] if not i["own"]]
    a["effect"] = _combine([i["effect"] for i in others]) if others else None
    states = [i["end_state"] for i in others if i["effect"] in ("removed", "partial")] or [i["end_state"] for i in others]
    a["end_state"] = (states[0] if len(set(states)) == 1 else _mixed_state(states)) if states else None
    outdated, eff = a["freshness"] == "outdated", a["effect"]
    if not others:
        a["verdict"] = CLEAN
    elif outdated and eff == "removed":
        a["verdict"] = LOST
    elif outdated and eff == "partial":
        a["verdict"] = PARTIAL_LOST
    elif outdated and eff == "preserved":
        a["verdict"] = STALE_KEPT
    elif outdated and eff == "absent_at_head":
        a["verdict"] = STALE_UNAFFECTED
    elif outdated:
        a["verdict"] = UNASSESSABLE
        a["reasons"].append("the content check could not place the intervening change (repeated text, whitespace-only change or a missing snapshot)")
    elif eff in ("removed", "partial"):
        a["verdict"] = FRESH_REMOVAL
    elif eff == "indeterminate":
        a["verdict"] = UNASSESSABLE
        a["reasons"].append("the content check could not place the previous change")
    else:
        a["verdict"] = CLEAN
    return a


def _mixed_state(states: list[str]) -> str:
    if "unknown" in states:
        return "unknown"
    if all(s in ("restored", "preserved") for s in states):
        return "restored"
    if all(s == "still missing" for s in states):
        return "still missing"
    return "partially restored"


def affected(item: dict) -> list[str]:
    """The lines of an intervening change that this write dropped: [kind, line]; `added` = the change put it in, `deleted` = it took it out."""
    return [pair for h in item["hunks"] for pair in h["dropped"]]
