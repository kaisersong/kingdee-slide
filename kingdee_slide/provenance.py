from __future__ import annotations

import hashlib
import subprocess
from pathlib import Path
from typing import Any

from bs4 import BeautifulSoup


ROOT = Path(__file__).resolve().parents[1]


def repository_head(root: str | Path = ROOT) -> str:
    try:
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=Path(root),
            check=True,
            capture_output=True,
            text=True,
            timeout=3,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    value = result.stdout.strip().lower()
    if len(value) != 40 or any(character not in "0123456789abcdef" for character in value):
        return ""
    return value


def artifact_evidence(
    artifact_path: str | Path,
    html_text: str,
    *,
    origin: str,
) -> dict[str, Any]:
    soup = BeautifulSoup(html_text, "html.parser")
    body = soup.body
    encoded = html_text.encode("utf-8")
    return {
        "artifact_path": str(Path(artifact_path).resolve()),
        "artifact_sha256": hashlib.sha256(encoded).hexdigest(),
        "scenario": str(body.get("data-scenario", "")) if body else "",
        "deck_id": str(body.get("data-deck-id", "")) if body else "",
        "deck_sha256": str(body.get("data-deck-sha256", "")) if body else "",
        "structure_sha256": (
            str(body.get("data-structure-sha256", "")) if body else ""
        ),
        "git_commit": repository_head(),
        "origin": origin,
    }
