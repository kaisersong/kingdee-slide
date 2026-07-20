from __future__ import annotations

import json
from pathlib import Path
from typing import Callable, Sequence, TypeVar


T = TypeVar("T")


def load_density_policy(path: str | Path | None = None) -> dict[str, object]:
    policy_path = Path(path) if path else Path(__file__).with_name("density-policy.json")
    return json.loads(policy_path.read_text(encoding="utf-8"))


def split_items_by_density(
    values: Sequence[T],
    text_of: Callable[[T], str],
) -> tuple[tuple[T, ...], ...]:
    if not values:
        return ()
    policy = load_density_policy()
    bands = policy["bands"]
    item_limit = int(bands["regular_max_items"])
    character_limit = int(bands["dense_text_chars"])
    chunks: list[tuple[T, ...]] = []
    current: list[T] = []
    current_characters = 0
    for value in values:
        characters = len(text_of(value))
        if current and (
            len(current) >= item_limit
            or current_characters + characters > character_limit
        ):
            chunks.append(tuple(current))
            current = []
            current_characters = 0
        current.append(value)
        current_characters += characters
    if current:
        chunks.append(tuple(current))
    return tuple(chunks)
