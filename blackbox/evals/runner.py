"""One command per evaluation: `python -m blackbox eval attribution|coordination|retrieval [--smoke]`."""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def main(name: str, out: Path | None, smoke: bool, args) -> int:
    if name == "attribution":
        from blackbox.evals import attribution
        out = out or ROOT / "evals" / "attribution" / "results"
        res = attribution.run(out)
        print((out / "RESULTS.md").read_text(encoding="utf-8"))
        print(f"raw results: {out / 'attribution-per-write.json'}, {out / 'attribution-per-write.csv'}")
        return 0 if res["oracle"]["agree"] == res["oracle"]["checked"] else 1
    if name == "coordination":
        from blackbox.evals import coordination
        return coordination.main(out, smoke, args)
    from blackbox.evals import retrieval
    return retrieval.main(out, smoke, args)
