"""Scrub already-recorded evidence of machine-specific strings (home paths, user and machine names) and re-seal the file hashes.

    python evals/milestone/scrub.py evals/milestone/trial [...]

Used once on trials recorded before the runner scrubbed JUnit reports and command lines. It touches ONLY text that names the machine; the measured results do not change,
and the offline reconstruction is run afterwards to prove they did not.
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from blackbox import capture, milestone  # noqa: E402

for arg in sys.argv[1:]:
    d = Path(arg)
    for p in sorted(d.rglob("*")):
        if p.is_file() and p.suffix in (".json", ".xml", ".md", ".jsonl", ".py") and p.name != "FILES.sha256.json":
            t = p.read_text(encoding="utf-8")
            s = capture.scrub_report(t, milestone.HOME_HINTS) if p.suffix == ".xml" else capture.sanitize_text(t, milestone.HOME_HINTS)
            if s != t:
                p.write_text(s, encoding="utf-8", newline="\n")
                print("scrubbed", p.relative_to(d).as_posix())
    milestone.seal(d)
