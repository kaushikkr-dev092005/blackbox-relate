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


def hazards(f: dict) -> str:
    lines = [f"HAZARDS  run={f['run']}"]
    if not (f["stale_reads"] or f["loops"] or f["hallucinations"]):
        return "\n".join(lines + ["  none found"])
    for s in f["stale_reads"]:
        lines.append(f"  STALE_READ [{s['severity']}]  {s['reader']} read {s['stale_version']} at #{s['read_seq']}; {s['other_agent']} replaced it "
                     f"with {s['lost_version']} at #{s['overwritten_at']}; {s['reader']} then wrote {s['clobbering_version']} at #{s['write_seq']} "
                     f"({s['lag']} events later), " + ("overwriting and losing that change" if s["overwrote_it"] else "on top of it"))
    for l in f["loops"]:
        lines.append(f"  LOOP [{l['severity']}]  {l['agent']} hit the same failing call with the same failing result {l['n']} times "
                     f"(events {', '.join('#' + str(s) for s in l['seqs'])})")
    for h in f["hallucinations"]:
        lines.append(f"  HALLUCINATED_API  `{h['missing']}` does not exist; introduced at #{h['introduced_at']} by "
                     f"{', '.join(h['agents'])}; reported missing {h['errors']} times (first at #{h['first_error']}); "
                     f"present in {len(h['versions'])} file versions")
    if "recorded" in f:
        lines.append(f"  recorded in the store: {f['recorded']['stale_reads']} STALE_READ/CLOBBERED pair(s), {f['recorded']['loops']} Loop node(s)")
    return "\n".join(lines)
