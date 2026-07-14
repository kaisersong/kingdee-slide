from __future__ import annotations

from dataclasses import replace
from typing import Iterable

from kingdee_slide.ir import Component, KingdeeDeck, Slide

from .model import StandardModel, StandardSlideSpec


MAX_LIST_ITEMS = 6
MAX_COMPONENTS = 4


def _chunked(values: list[object], size: int) -> Iterable[list[object]]:
    for index in range(0, len(values), size):
        yield values[index : index + size]


def _split_spec(spec: StandardSlideSpec) -> tuple[StandardSlideSpec, ...]:
    if len(spec.components) == 1:
        component = spec.components[0]
        if component.kind in {"bullet-list", "info-cards", "metrics", "timeline", "matrix"}:
            items = component.data.get("items")
            if isinstance(items, list) and len(items) > MAX_LIST_ITEMS:
                return tuple(
                    replace(
                        spec,
                        title=spec.title if index == 0 else f"{spec.title}（续）",
                        components=(
                            Component(
                                kind=component.kind,
                                data={**component.data, "items": chunk},
                                source_refs=component.source_refs,
                            ),
                        ),
                    )
                    for index, chunk in enumerate(_chunked(items, MAX_LIST_ITEMS))
                )
    if len(spec.components) > MAX_COMPONENTS:
        return tuple(
            replace(
                spec,
                title=spec.title if index == 0 else f"{spec.title}（续）",
                components=tuple(chunk),
            )
            for index, chunk in enumerate(_chunked(list(spec.components), MAX_COMPONENTS))
        )
    return (spec,)


def _layout(spec: StandardSlideSpec) -> str:
    if spec.layout in {"wide", "two-column", "grid", "stacked"}:
        return spec.layout
    count = len(spec.components)
    if count <= 1:
        return "wide"
    if count == 2:
        return "two-column"
    return "grid"


def plan_standard(model: StandardModel) -> KingdeeDeck:
    slides: list[Slide] = []

    def add(role: str, title: str, **kwargs: object) -> None:
        slides.append(
            Slide(
                id=f"slide-{len(slides) + 1:02d}",
                role=role,
                title=title,
                **kwargs,
            )
        )

    add(
        "cover",
        str(model.metadata["title"]),
        subtitle=str(model.metadata.get("subtitle", "")),
    )
    if len(model.sections) >= 2:
        add(
            "agenda",
            "目录",
            subtitle="\n".join(section.title for section in model.sections),
        )
    for section in model.sections:
        add("section", section.title, subtitle=section.subtitle)
        for source_spec in section.slides:
            for spec in _split_spec(source_spec):
                add(
                    "content",
                    spec.title,
                    subtitle=spec.subtitle,
                    layout=_layout(spec),
                    components=spec.components,
                    notes=spec.notes,
                    source_refs=spec.source_refs,
                )
    add(
        "closing",
        str(model.closing.get("title", "谢谢")),
        subtitle=str(model.closing.get("subtitle", "")),
    )
    return KingdeeDeck(
        deck_id=str(model.metadata.get("deck_id", "kingdee-standard")),
        scenario="standard",
        metadata=model.metadata,
        slides=tuple(slides),
        source_trace=model.source_trace,
    )
