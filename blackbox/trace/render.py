"""Plain-text rendering of blame and hazard results for the terminal. No colour dependence; safe to paste into docs."""
from __future__ import annotations


def _kinds(d: dict) -> str:
    return ", ".join(f"{n} {k}" for k, n in d["by_kind"].items()) or "none"


def blame(r: dict) -> str:
    t = r["target"]
    lines = [f"BLAME  run={r['run']}  target=#{t['seq']} {t['kind']} {t['name']} by {t['agent']} [{t['status']}]", "",
             f"Ancestor cone (what influenced it): {r['ancestors']['count']} events  ({_kinds(r['ancestors'])})",
             f"  by agent: " + ", ".join(f"{a} {n}" for a, n in r["ancestors"]["by_agent"].items()),
             f"Descendant cone (blast radius):     {r['descendants']['count']} events  ({_kinds(r['descendants'])})", "",
             f"Root-cause CANDIDATES ({r['candidate_count']} file writes in the cone; top {len(r['candidates'])} by recorded evidence):"]
    for i, c in enumerate(r["candidates"], 1):
        lines.append(f"  {i}. #{c['seq']} {c['agent']} wrote {c['file']} -> {c['version']}   (score {c['score']})")
        lines += [f"       - {e}" for e in c["evidence"]]
        if c.get("path"):
            lines.append("       causal path: " + "  <-  ".join(c["path"]["labels"]) + f"   [{', '.join(c['path']['rules'])}]")
    lines += ["", "Note: " + r["caveat"]]
    return "\n".join(lines)


def _ago(s: dict) -> str:
    return f"{s['lag']} events later" if s["lag"] != 1 else "1 event later"


def coverage_line(c: dict) -> str:
    """What was and was not checked. Without this, `none found` cannot tell a clean run from one nothing could be concluded about."""
    if not c["writes"]:
        return "no file write replaced an earlier version, so there was nothing to assess"
    parts = [f"{c['clean']} clean"] if c["clean"] else []
    if c["stale_preserved"]:
        parts.append(f"{c['stale_preserved']} from an outdated read that kept the intervening change")
    if c["removal_after_fresh_read"]:
        parts.append(f"{c['removal_after_fresh_read']} removed an earlier change after a fresh read (a content fact; intent is not recorded)")
    if c["lost"] or c["partial"]:
        parts.append(f"{c['lost']} lost update(s), {c['partial']} partial")
    text = f"assessed {c['assessed']} of {c['writes']} file writes ({'; '.join(parts) or 'none concluded'})"
    if c["unassessable"]:
        text += f"; {c['unassessable']} could NOT be assessed (see the reasons below), which is not the same as clean"
    return text


def hazards(f: dict) -> str:
    lines = [f"HAZARDS  run={f['run']}"]
    cov = f.get("coverage")
    loss = {(c["write_seq"], c["overwritten_at"]) for c in f.get("clobbered", [])}
    for c in f.get("clobbered", []):
        what = "removed that change" if c["effect"] == "removed" else "removed part of that change"
        shown = "; ".join(("lost " if kind == "added" else "re-added ") + repr(line) for kind, line in c["affected"][:3])
        lines.append(f"  CLOBBERED [{c['severity']}]  {c['reader']} read {c['stale_version']} at #{c['read_seq']}; {c['other_agent']} replaced it "
                     f"with {c['lost_version']} at #{c['overwritten_at']}; {c['reader']} then wrote {c['clobbering_version']} at #{c['write_seq']} "
                     f"({_ago(c)}) and {what} ({shown}). End state: {c['end_state']}")
    for s in f.get("stale_reads", []):
        if (s["write_seq"], s["overwritten_at"]) in loss:
            continue
        verdict = {"preserved": "the result kept that change, so nothing was lost to this write",
                   "absent_at_head": "that change was already gone from the head, so this write did not remove it",
                   "indeterminate": "whether that change survived could not be established"}.get(s["effect"], s["effect"])
        lines.append(f"  STALE_READ [{s['severity']}]  {s['reader']} read {s['stale_version']} at #{s['read_seq']}; {s['other_agent']} replaced it "
                     f"with {s['lost_version']} at #{s['overwritten_at']}; {s['reader']} then wrote {s['clobbering_version']} at #{s['write_seq']}: {verdict}.")
    for l in f["loops"]:
        lines.append(f"  LOOP [{l['severity']}]  {l['agent']} hit the same failing call with the same failing result {l['n']} times "
                     f"(events {', '.join('#' + str(s) for s in l['seqs'])})")
    for h in f["hallucinations"]:
        lines.append(f"  HALLUCINATED_API  `{h['missing']}` does not exist; introduced at #{h['introduced_at']} by "
                     f"{', '.join(h['agents'])}; reported missing {h['errors']} times (first at #{h['first_error']}); "
                     f"present in {len(h['versions'])} file versions")
    if len(lines) == 1:
        lines.append("  none found")
    if cov is not None:
        lines.append("  " + coverage_line(cov))
        for a in f["assessments"]:
            if a["verdict"] == "unassessable":
                lines.append(f"    #{a['write_seq']} {a['writer']} wrote {a['path']}: unassessable. " + "; ".join(a["reasons"]))
    if "recorded" in f:
        r = f["recorded"]
        lines.append(f"  recorded in the store: {r['assessments']} assessment(s), {r['stale_reads']} STALE_READ and {r['clobbered']} CLOBBERED edge(s), "
                     f"{r['loops']} Loop node(s)")
    return "\n".join(lines)