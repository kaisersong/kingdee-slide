from __future__ import annotations

import hashlib
import json
from typing import Any, Iterable

from bs4 import BeautifulSoup, Tag

from kingdee_slide.ir import KingdeeDeck, Slide


def effective_layout(slide: Slide) -> str:
    if slide.role != "content":
        return slide.role
    if slide.layout:
        return slide.layout
    count = len(slide.components)
    if count <= 1:
        return "wide"
    if count == 2:
        return "two-column"
    return "grid"


def deck_structure(deck: KingdeeDeck) -> tuple[dict[str, Any], ...]:
    return tuple(
        {
            "id": slide.id,
            "role": slide.role,
            "layout": effective_layout(slide),
            "component_roles": [component.kind for component in slide.components],
        }
        for slide in deck.slides
    )


def html_structure(slides: Iterable[Tag]) -> tuple[dict[str, Any], ...]:
    return tuple(
        {
            "id": str(slide.get("id", "")),
            "role": str(slide.get("data-role", "")),
            "layout": str(slide.get("data-layout", "")),
            "component_roles": [
                str(component.get("data-component-role", ""))
                for component in slide.select("[data-component-role]")
            ],
        }
        for slide in slides
    )


def structure_sha256(structure: Iterable[dict[str, Any]]) -> str:
    payload = json.dumps(
        list(structure),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def structure_from_html(html_text: str) -> tuple[dict[str, Any], ...]:
    soup = BeautifulSoup(html_text, "html.parser")
    return html_structure(soup.select("section.slide"))
