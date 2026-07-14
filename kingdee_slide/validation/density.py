from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Sequence, TypeVar


@dataclass(frozen=True)
class DensityBudget:
    columns: int
    empty_slots: int
    body_font_px: int
    requires_split: bool


T = TypeVar("T")


def load_density_policy(path: str | Path | None = None) -> dict[str, object]:
    policy_path = Path(path) if path else Path(__file__).with_name("density-policy.json")
    return json.loads(policy_path.read_text(encoding="utf-8"))


def calculate_density_budget(item_count: int, text_chars: int) -> DensityBudget:
    if item_count < 1:
        return DensityBudget(columns=1, empty_slots=0, body_font_px=24, requires_split=False)
    policy = load_density_policy()
    bands = policy["bands"]
    sparse_max = int(bands["sparse_max_items"])
    regular_max = int(bands["regular_max_items"])
    dense_chars = int(bands["dense_text_chars"])
    requires_split = item_count > regular_max or text_chars > dense_chars
    if item_count == 1:
        return DensityBudget(1, 0, 30, requires_split)
    if item_count <= sparse_max:
        return DensityBudget(item_count, 0, 24, requires_split)
    columns = 2
    empty_slots = (columns - (item_count % columns)) % columns
    return DensityBudget(columns, empty_slots, 18 if requires_split else 21, requires_split)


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
