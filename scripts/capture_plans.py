"""Write docs/QUERY_PLANS.md: the real Q1-Q5 statements and their EXPLAIN plans from Relate.

Run: python scripts/capture_plans.py [store]
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import relate  # noqa: E402

from blackbox import queries  # noqa: E402
from blackbox.store import open_store  # noqa: E402


def render(node: dict, depth: int = 0) -> list[str]:
    est = node.get("estimated_rows")
    line = "  " * depth + node["operator"]
    if node.get("details"):
        line += f"  [{node['details']}]"
    if est is not None:
        line += f"  (est. rows {est})"
    out = [line]
    for child in node.get("children") or []:
        out += render(child, depth + 1)
    return out


def main() -> int:
    store = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "stores" / "demo-flight.rl"
    conn = open_store(store, read_only=True)
    parts = [
        "# Query plans\n",
        f"`EXPLAIN` output from Relate {relate.__version__ if hasattr(relate, '__version__') else '1.5.0'} "
        f"on `{store.name}`, produced by `python scripts/capture_plans.py`. Operators are the engine's own; "
        "estimated rows are the planner's guesses (`defaulted` means no statistics, not a measurement).\n",
    ]
    for key in ("Q1", "Q2", "Q3", "Q4", "Q5"):
        preset = queries.PRESETS[key]
        params = queries.fill_params(conn, key)
        cur = conn.execute("EXPLAIN " + preset["cypher"], params)
        cur.fetchall()
        plan = cur.consume().plan
        parts.append(f"## {key}: {preset['title']}\n\n{preset['about']}\n")
        parts.append("```cypher\n" + preset["cypher"] + "\n```\n")
        parts.append("```text\n" + "\n".join(render(plan["root"])) + "\n```\n")
    conn.close()
    out = ROOT / "docs" / "QUERY_PLANS.md"
    out.write_text("\n".join(parts), encoding="utf-8")
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())