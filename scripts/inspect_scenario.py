"""Dev tool: run a scenario in memory and print its test runs, file-version history and final failures."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from blackbox.trace.engine import Engine  # noqa: E402
from blackbox.trace.scenarios import SCENARIOS  # noqa: E402

name = sys.argv[1] if len(sys.argv) > 1 else "planted"
e = Engine(SCENARIOS[name]())
evs = e.run()
print(f"--- {name}: {len(evs)} events; test runs:")
for x in evs:
    if x.kind == "test_run":
        d = json.loads(x.payload)
        print(f"  #{x.seq:3d} {x.step:14s} {x.status}  pass={d['passed']} fail={len(d['failed'])}")
for path in ("ledger/lineitem.py", "ledger/report.py", "ledger/payments.py"):
    print(f"--- versions of {path}:")
    for v in e.versions.get(path, []):
        flags = [f for f, cond in (("validation", "require_non_negative" in v.content), ("half_up fix", "round_half_up(" in v.content),
                                   ("hallucinated api", "round_half_up_cents" in v.content)) if cond]
        print(f"   {v.id:28s} writer seq {v.writer_seq}  {flags}")
last = [x for x in evs if x.kind == "test_run"][-1]
d = json.loads(last.payload)
print("--- final failures:")
for n, m in d["failed"].items():
    print("  ", n.split("::")[-1], "->", m[:100])
