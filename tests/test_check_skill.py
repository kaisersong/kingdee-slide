import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_repository_local_skill_checker_accepts_portable_scaffold():
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts/check_skill.py"), str(ROOT)],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "skill structure ok" in result.stdout
