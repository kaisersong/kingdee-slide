from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Mapping


@dataclass(frozen=True)
class BrandContract:
    id: str
    font_stack: tuple[str, ...]
    colors: Mapping[str, str]
    type_scale: Mapping[str, int]
    allowed_components: Mapping[str, frozenset[str]]
    cover_identity_fields: frozenset[str]


_COLORS = {
    "blue": "#2A71EC",
    "cyan": "#46CCFE",
    "gold": "#FFC000",
    "navy": "#123B7A",
    "text": "#10223F",
    "muted": "#5B6B82",
    "card": "#F4F8FF",
    "canvas": "#E8EEF7",
    "border": "#DCE7F7",
    "white": "#FFFFFF",
}
_TYPE_SCALE = {
    "cover_min": 48,
    "title_min": 30,
    "subtitle_min": 20,
    "body_min": 18,
    "label_min": 18,
    "aux_min": 16,
    "footer_min": 12,
}
_CONTENT_COMPONENTS = frozenset(
    {
        "statement",
        "bullet-list",
        "info-cards",
        "metrics",
        "comparison",
        "process",
        "timeline",
        "matrix",
        "quote",
        "image",
        "simple-table",
    }
)
_ALLOWED_COMPONENTS = {
    "cover": frozenset(),
    "agenda": frozenset(),
    "section": frozenset(),
    "content": _CONTENT_COMPONENTS,
    "closing": frozenset(),
}


KINGDEE_BRAND = BrandContract(
    id="kingdee-standard-v1",
    font_stack=(
        "Microsoft YaHei",
        "微软雅黑",
        "PingFang SC",
        "Noto Sans CJK SC",
        "Arial",
        "sans-serif",
    ),
    colors=MappingProxyType(_COLORS),
    type_scale=MappingProxyType(_TYPE_SCALE),
    allowed_components=MappingProxyType(_ALLOWED_COMPONENTS),
    cover_identity_fields=frozenset(
        {
            "title",
            "subtitle",
            "speaker",
            "department",
            "meeting_group",
            "edition",
            "date_location",
            "confidentiality",
        }
    ),
)
