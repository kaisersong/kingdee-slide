#!/usr/bin/env python3
from __future__ import annotations

import sys
from pathlib import Path


REQUIRED_PATHS = (
    "SKILL.md",
    "agents/openai.yaml",
    "scripts",
    "references",
    "assets",
    "references/media.md",
)
PLACEHOLDERS = ("TODO", "TBD", "<placeholder>")


def check_skill(root: Path) -> list[str]:
    errors: list[str] = []
    for relative in REQUIRED_PATHS:
        if not (root / relative).exists():
            errors.append(f"missing required path: {relative}")

    skill_path = root / "SKILL.md"
    if skill_path.is_file():
        text = skill_path.read_text(encoding="utf-8")
        if not text.startswith("---\n") or "\n---\n" not in text[4:]:
            errors.append("SKILL.md must contain YAML frontmatter")
        if "name: kingdee-slide" not in text:
            errors.append("SKILL.md name must be kingdee-slide")
        for placeholder in PLACEHOLDERS:
            if placeholder in text:
                errors.append(f"SKILL.md contains placeholder: {placeholder}")
        for token in ("references/media.md", "512 KiB", "<deck>.assets"):
            if token not in text:
                errors.append(f"SKILL.md missing media contract token: {token}")

    metadata_path = root / "agents/openai.yaml"
    if metadata_path.is_file():
        text = metadata_path.read_text(encoding="utf-8")
        for key in ("display_name:", "short_description:", "default_prompt:"):
            if key not in text:
                errors.append(f"agents/openai.yaml missing {key}")

    return errors


def main(argv: list[str]) -> int:
    root = Path(argv[1] if len(argv) > 1 else ".").resolve()
    errors = check_skill(root)
    if errors:
        for error in errors:
            print(f"ERROR: {error}")
        return 1
    print(f"skill structure ok: {root}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
