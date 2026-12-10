"""Rebuild the DERIVED data of a trace store (hazard edges, assessments, loops, waste classes) with the current algorithm.

Recorded history is never touched: events, file versions and the hash chain stay byte-identical, so every `verify --pin` still
passes. Only edges and nodes that are computed from the history are replaced:

    STALE_READ / CLOBBERED edges, Assessment nodes, Loop nodes, Event.waste, Run.assessment_algo

Use it on a store written before `assess/2` (whose CLOBBERED edges came from the old order-only rule). Idempotent.

    python scripts/migrate_derived.py [--store stores/trace.rl] [--pin stores/trace.pins.json]

The script checks the pins before AND after, and refuses to write if the store does not verify to begin with. Run it on a copy
first when in doubt: `copy stores\\trace.rl runs\\copy.rl` then `--store runs\\copy.rl`.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from blackbox.store import open_store  # noqa: E402
from blackbox.trace import hazards, verify, waste  # noqa: E402


def migrate(store: Path, pin: Path | None) -> dict:
    conn = open_store(store)
    try:
        before = verify.verify_store(conn, pins=json.loads(pin.read_text(encoding="utf-8")) if pin else None)
        if not all(r.ok for r in before):
            raise SystemExit("refusing to migrate: the store does not verify\n" + verify.render(before))
        report = {}
        # forks are unexecuted copies (a draft awaiting replay): their derived data is the replay's, not theirs
        for run in [r["id"] for r in (x.data() for x in conn.execute("MATCH (r:Run) WHERE r.kind <> 'fork' RETURN r.id AS id ORDER BY id").fetchall())]:
            was_stale = hazards.stale_derived(conn, run)
            conn.autocommit = False
            try:
                found = hazards.find(conn, run)
                recorded = hazards.materialise(conn, run, found)
                waste.materialise(conn, run)
                conn.commit()
            except BaseException:
                conn.rollback()
                raise
            finally:
                conn.autocommit = True
            report[run] = {"was_stale": was_stale, **recorded, "coverage": found["coverage"]}
        after = verify.verify_store(conn, pins=json.loads(pin.read_text(encoding="utf-8")) if pin else None)
        if not all(r.ok for r in after):
            raise SystemExit("the store no longer verifies after migration (this must not happen)\n" + verify.render(after))
        return report
    finally:
        conn.close()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--store", default=str(ROOT / "stores" / "trace.rl"))
    ap.add_argument("--pin", default=str(ROOT / "stores" / "trace.pins.json"))
    args = ap.parse_args()
    pin = Path(args.pin)
    report = migrate(Path(args.store), pin if pin.exists() else None)
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
