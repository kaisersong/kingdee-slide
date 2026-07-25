from __future__ import annotations

from dataclasses import replace
from typing import Any, Iterable

from kingdee_slide.errors import ContractError
from kingdee_slide.ir import Component, KingdeeDeck, Slide
from kingdee_slide.validation.density import load_density_policy, split_items_by_density

from .layout_contract import infer_standard_layout
from .model import StandardModel, StandardSlideSpec
from .policy import source_fact_assurance, source_trace_coverage


def _chunked(values: list[object], size: int) -> Iterable[list[object]]:
    for index in range(0, len(values), size):
        yield values[index : index + size]


def _split_spec(
    spec: StandardSlideSpec, *, strict: bool = False
) -> tuple[StandardSlideSpec, ...]:
    if len(spec.components) == 1:
        component = spec.components[0]
        item_field = {
            "bullet-list": "items",
            "info-cards": "items",
            "metrics": "items",
            "process": "steps",
            "timeline": "items",
            "matrix": "items",
            "simple-table": "rows",
            "icon-grid": "items",
            "icon-feature-list": "items",
        }.get(component.kind)
        if item_field:
            items = component.data.get(item_field)
            if isinstance(items, list):
                chunks = (
                    tuple(tuple(chunk) for chunk in _chunked(items, 8))
                    if component.kind == "simple-table"
                    else split_items_by_density(items, _item_text)
                )
            else:
                chunks = ()
            if len(chunks) > 1:
                if strict:
                    raise ContractError(
                        "strict standard automatic split cannot preserve explicit "
                        "source and intent mapping"
                    )
                return tuple(
                    replace(
                        spec,
                        title=spec.title if index == 0 else f"{spec.title}（续）",
                        components=(
                            Component(
                                kind=component.kind,
                                data={**component.data, item_field: list(chunk)},
                                source_refs=component.source_refs,
                            ),
                        ),
                    )
                    for index, chunk in enumerate(chunks)
                )
    component_limit = int(load_density_policy()["bands"]["regular_max_items"])
    if len(spec.components) > component_limit:
        if strict:
            raise ContractError(
                "strict standard automatic split cannot preserve explicit "
                "source and intent mapping"
            )
        return tuple(
            replace(
                spec,
                title=spec.title if index == 0 else f"{spec.title}（续）",
                components=tuple(chunk),
            )
            for index, chunk in enumerate(_chunked(list(spec.components), component_limit))
        )
    return (spec,)


def _item_text(value: Any) -> str:
    if isinstance(value, dict):
        return " ".join(str(item) for item in value.values())
    return str(value)


def _layout(spec: StandardSlideSpec) -> str:
    return infer_standard_layout(spec.layout, spec.components)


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
            for spec in _split_spec(source_spec, strict=model.strict):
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
        notes=str(model.closing.get("notes", "")),
        source_refs=tuple(model.closing.get("source_refs", ())),
    )
    if model.legal:
        add("legal", "法律声明")
    metadata = {
        **model.metadata,
        "source_trace_coverage": source_trace_coverage(model),
        "source_fact_assurance": source_fact_assurance(model),
        "source_registry": [entry.to_dict() for entry in model.source_registry],
    }
    if model.presentation_contract is not None:
        metadata["presentation_contract"] = model.presentation_contract.to_dict()
    return KingdeeDeck(
        deck_id=str(model.metadata.get("deck_id", "kingdee-standard")),
        scenario="standard",
        metadata=metadata,
        slides=tuple(slides),
        source_trace=model.source_trace,
    )
