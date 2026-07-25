from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any, Iterable

from kingdee_slide.errors import ContractError
from kingdee_slide.ir import Component, KingdeeDeck, Slide
from kingdee_slide.validation.density import load_density_policy, split_items_by_density

from .layout_contract import infer_standard_layout
from .model import StandardModel, StandardSlideSpec
from .policy import (
    _json_pointer_leaf_paths,
    source_fact_assurance,
    source_trace_coverage,
    source_trace_coverage_matrix,
)


def _chunked(values: list[object], size: int) -> Iterable[list[object]]:
    for index in range(0, len(values), size):
        yield values[index : index + size]


@dataclass(frozen=True)
class _ComponentSource:
    index: int
    item_field: str = ""
    item_indices: tuple[int, ...] = ()


@dataclass(frozen=True)
class _SplitSpec:
    spec: StandardSlideSpec
    component_sources: tuple[_ComponentSource, ...]


def _split_spec(
    spec: StandardSlideSpec, *, strict: bool = False
) -> tuple[_SplitSpec, ...]:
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
                planned: list[_SplitSpec] = []
                item_offset = 0
                for index, chunk in enumerate(chunks):
                    item_indices = tuple(
                        range(item_offset, item_offset + len(chunk))
                    )
                    planned.append(
                        _SplitSpec(
                            spec=replace(
                                spec,
                                title=(
                                    spec.title
                                    if index == 0
                                    else f"{spec.title}（续）"
                                ),
                                components=(
                                    Component(
                                        kind=component.kind,
                                        data={
                                            **component.data,
                                            item_field: list(chunk),
                                        },
                                        source_refs=component.source_refs,
                                    ),
                                ),
                            ),
                            component_sources=(
                                _ComponentSource(
                                    0,
                                    item_field=item_field,
                                    item_indices=item_indices,
                                ),
                            ),
                        )
                    )
                    item_offset += len(chunk)
                return tuple(planned)
    component_limit = int(load_density_policy()["bands"]["regular_max_items"])
    if len(spec.components) > component_limit:
        if strict:
            raise ContractError(
                "strict standard automatic split cannot preserve explicit "
                "source and intent mapping"
            )
        planned = []
        for index, chunk in enumerate(
            _chunked(list(spec.components), component_limit)
        ):
            component_offset = index * component_limit
            planned.append(
                _SplitSpec(
                    spec=replace(
                        spec,
                        title=(
                            spec.title
                            if index == 0
                            else f"{spec.title}（续）"
                        ),
                        components=tuple(chunk),
                    ),
                    component_sources=tuple(
                        _ComponentSource(component_offset + offset)
                        for offset in range(len(chunk))
                    ),
                )
            )
        return tuple(planned)
    return (
        _SplitSpec(
            spec=spec,
            component_sources=tuple(
                _ComponentSource(index)
                for index in range(len(spec.components))
            ),
        ),
    )


def _item_text(value: Any) -> str:
    if isinstance(value, dict):
        return " ".join(str(item) for item in value.values())
    return str(value)


def _layout(spec: StandardSlideSpec) -> str:
    return infer_standard_layout(spec.layout, spec.components)


def plan_standard(model: StandardModel) -> KingdeeDeck:
    slides: list[Slide] = []
    coverage_targets: list[dict[str, object]] = []

    def add(role: str, title: str, **kwargs: object) -> Slide:
        slide = Slide(
            id=f"slide-{len(slides) + 1:02d}",
            role=role,
            title=title,
            **kwargs,
        )
        slides.append(slide)
        return slide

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
    for section_index, section in enumerate(model.sections):
        add("section", section.title, subtitle=section.subtitle)
        for source_slide_index, source_spec in enumerate(section.slides):
            source_slide_base = (
                f"/sections/{section_index}/slides/{source_slide_index}"
            )
            for planned in _split_spec(source_spec, strict=model.strict):
                spec = planned.spec
                slide = add(
                    "content",
                    spec.title,
                    subtitle=spec.subtitle,
                    layout=_layout(spec),
                    components=spec.components,
                    notes=spec.notes,
                    source_refs=spec.source_refs,
                )
                expected_slide_paths = [f"{source_slide_base}/title"]
                if source_spec.subtitle.strip():
                    expected_slide_paths.append(
                        f"{source_slide_base}/subtitle"
                    )
                coverage_targets.append(
                    {
                        "kind": "slide",
                        "identity": slide.id,
                        "expected_paths": tuple(expected_slide_paths),
                        "refs": spec.source_refs,
                    }
                )
                for component_index, component_source in enumerate(
                    planned.component_sources
                ):
                    source_component_base = (
                        f"{source_slide_base}/components/"
                        f"{component_source.index}/data"
                    )
                    source_component = source_spec.components[
                        component_source.index
                    ]
                    expected_component_paths = _json_pointer_leaf_paths(
                        source_component.data,
                        source_component_base,
                    )
                    if component_source.item_field:
                        item_prefix = (
                            f"{source_component_base}/"
                            f"{component_source.item_field}/"
                        )
                        selected_prefixes = tuple(
                            f"{item_prefix}{index}"
                            for index in component_source.item_indices
                        )
                        expected_component_paths = tuple(
                            path
                            for path in expected_component_paths
                            if not path.startswith(item_prefix)
                            or any(
                                path == prefix
                                or path.startswith(f"{prefix}/")
                                for prefix in selected_prefixes
                            )
                        )
                    coverage_targets.append(
                        {
                            "kind": "component",
                            "identity": (
                                f"{slide.id}.components[{component_index}]"
                            ),
                            "expected_paths": expected_component_paths,
                            "refs": slide.components[
                                component_index
                            ].source_refs,
                            "component_base": source_component_base,
                        }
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
        "source_trace_coverage_matrix": source_trace_coverage_matrix(
            model,
            targets=coverage_targets,
        ),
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
