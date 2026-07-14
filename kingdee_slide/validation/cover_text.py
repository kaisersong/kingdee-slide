from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Mapping


@lru_cache(maxsize=1)
def load_cover_text_policy() -> dict[str, object]:
    path = Path(__file__).with_name("cover-text-policy.json")
    return json.loads(path.read_text(encoding="utf-8"))


def validate_cover_text(fields: Mapping[str, object]) -> tuple[tuple[str, str], ...]:
    policy = load_cover_text_policy()
    patterns = tuple(re.compile(pattern, re.IGNORECASE) for pattern in policy["kpi_patterns"])
    identity_patterns = {
        field: re.compile(pattern, re.IGNORECASE)
        for field, pattern in policy.get("numeric_identity_patterns", {}).items()
    }
    issues: list[tuple[str, str]] = []
    for field, raw_value in fields.items():
        value = str(raw_value or "").strip()
        if not value:
            continue
        identity = identity_patterns.get(field)
        if identity and identity.fullmatch(value):
            continue
        for pattern in patterns:
            match = pattern.search(value)
            if match:
                issues.append((field, match.group(0)))
                break
    return tuple(issues)
