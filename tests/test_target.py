import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def test_verify_target_script_passes():
    proc = subprocess.run([sys.executable, str(REPO / "scripts" / "verify_target.py")],
                          capture_output=True, text=True, timeout=300)
    assert proc.returncode == 0, proc.stdout + proc.stderr