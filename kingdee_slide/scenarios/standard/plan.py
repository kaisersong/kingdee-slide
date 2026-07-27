from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any, Iterable

from kingdee_slide.errors import ContractError
from kingdee_slide.fragmentation import (
    FragmentPartitionRecord,
    FragmentPartitions,
    expected_source_fragment_partition_records,
    load_fragmentation_policy,
    replay_fragment_candidate_projection,
)
from kingdee_slide.ir import (
    COMPONENT_COLLECTION_FIELDS,
    Component,
    KingdeeDeck,
    Slide,
    validate_structured_identity,
)
from kingdee_slide.validation.density import load_density_policy, split_items_by_density

from .layout_contract import infer_standard_layout
from .model import StandardModel, StandardSlideSpec
from .normalize import validate_standard_identity_v1_model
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


def _deck_metadata(
    model: StandardModel,
    coverage_targets: list[dict[str, object]],
) -> dict[str, Any]:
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
    return metadata


def _structured_split_specs(
    source_spec: StandardSlideSpec,
    record: FragmentPartitionRecord,
) -> tuple[_SplitSpec, ...]:
    components_by_id = {
        component.id: (index, component)
        for index, component in enumerate(source_spec.components)
    }
    planned: list[_SplitSpec] = []
    if record.family_kind == "multi-component":
        if (
            tuple(component.id for component in source_spec.components)
            != record.input_member_ids
        ):
            raise ContractError(
                f"fragment members drift from components for {source_spec.id}"
            )
        for fragment in record.fragments:
            components = tuple(
                components_by_id[member_id][1]
                for member_id in fragment.member_ids
            )
            planned.append(
                _SplitSpec(
                    spec=replace(
                        source_spec,
                        title=(
                            source_spec.title
                            if fragment.ordinal == 1
                            else f"{source_spec.title}（续）"
                        ),
                        components=components,
                    ),
                    component_sources=tuple(
                        _ComponentSource(components_by_id[member_id][0])
                        for member_id in fragment.member_ids
                    ),
                )
            )
        return tuple(planned)

    if len(source_spec.components) != 1:
        raise ContractError(
            f"single-collection fragment requires one component: {source_spec.id}"
        )
    component = source_spec.components[0]
    if component.id != record.base_component_id:
        raise ContractError(
            f"fragment base component drift for {source_spec.id}"
        )
    collection_fields = COMPONENT_COLLECTION_FIELDS.get(component.kind, ())
    if len(collection_fields) != 1:
        raise ContractError(
            f"fragment collection field is not registered for {source_spec.id}"
        )
    field_name = collection_fields[0]
    raw_items = component.data.get(field_name)
    if not isinstance(raw_items, list):
        raise ContractError(
            f"fragment collection is not an array for {source_spec.id}"
        )
    items_by_id = {
        item["id"]: (index, item)
        for index, item in enumerate(raw_items)
    }
    if tuple(item["id"] for item in raw_items) != record.input_member_ids:
        raise ContractError(
            f"fragment members drift from items for {source_spec.id}"
        )
    for fragment in record.fragments:
        if fragment.component_id is None:
            raise ContractError(
                f"fragment component mapping missing for {source_spec.id}"
            )
        selected = [items_by_id[member_id][1] for member_id in fragment.member_ids]
        planned.append(
            _SplitSpec(
                spec=replace(
                    source_spec,
                    title=(
                        source_spec.title
                        if fragment.ordinal == 1
                        else f"{source_spec.title}（续）"
                    ),
                    components=(
                        replace(
                            component,
                            id=fragment.component_id,
                            data={
                                **component.data,
                                field_name: selected,
                            },
                        ),
                    ),
                ),
                component_sources=(
                    _ComponentSource(
                        0,
                        item_field=field_name,
                        item_indices=tuple(
                            items_by_id[member_id][0]
                            for member_id in fragment.member_ids
                        ),
                    ),
                ),
            )
        )
    return tuple(planned)


def _validate_fragment_emission(
    deck: KingdeeDeck,
    records: tuple[FragmentPartitionRecord, ...],
) -> None:
    slide_by_id = {slide.id: slide for slide in deck.slides}
    expected_content_ids = {
        fragment.slide_id
        for record in records
        for fragment in record.fragments
    }
    actual_content_ids = {
        slide.id for slide in deck.slides if slide.role == "content"
    }
    if actual_content_ids != expected_content_ids:
        raise ContractError("fragment emitted content slide set drift")
    for record in records:
        for fragment in record.fragments:
            slide = slide_by_id.get(fragment.slide_id)
            if slide is None or slide.semantic_key != fragment.semantic_key:
                raise ContractError("fragment emitted slide mapping drift")
            if record.family_kind == "multi-component":
                if (
                    fragment.component_id is not None
                    or tuple(component.id for component in slide.components)
                    != fragment.member_ids
                ):
                    raise ContractError("fragment emitted component mapping drift")
            else:
                if (
                    len(slide.components) != 1
                    or slide.components[0].id != fragment.component_id
                ):
                    raise ContractError("fragment emitted component mapping drift")
                field_name = COMPONENT_COLLECTION_FIELDS[
                    slide.components[0].kind
                ][0]
                items = slide.components[0].data[field_name]
                if tuple(item["id"] for item in items) != fragment.member_ids:
                    raise ContractError("fragment emitted item mapping drift")


def _plan_standard_structured(model: StandardModel) -> KingdeeDeck:
    if model.fragment_projection is None:
        raise ContractError(
            "structured standard model requires fragment projection"
        )
    rebuilt_projection = validate_standard_identity_v1_model(model)
    stored_projection = replay_fragment_candidate_projection(
        model.fragment_projection
    )
    if rebuilt_projection != stored_projection:
        raise ContractError("structured standard fragment projection drift")
    frozen_policy = load_fragmentation_policy()
    records = expected_source_fragment_partition_records(
        rebuilt_projection,
        frozen_policy,
    )
    envelope = FragmentPartitions(
        version=1,
        policy_ref=frozen_policy.policy_ref,
        families=records,
    )
    source_slide_specs = tuple(
        slide
        for section in model.sections
        for slide in section.slides
    )
    source_specs = {slide.id: slide for slide in source_slide_specs}
    if len(source_specs) != len(source_slide_specs):
        raise ContractError("structured source slide identity drift")
    record_by_base = {record.base_slide_id: record for record in records}
    if set(record_by_base) != set(source_specs):
        missing = sorted(set(source_specs) - set(record_by_base))
        extra = sorted(set(record_by_base) - set(source_specs))
        raise ContractError(
            f"fragment record set drift: missing={missing}, extra={extra}"
        )

    slides: list[Slide] = []
    coverage_targets: list[dict[str, object]] = []

    def add(
        slide_id: str,
        role: str,
        title: str,
        **kwargs: object,
    ) -> Slide:
        slide = Slide(
            id=slide_id,
            role=role,
            title=title,
            semantic_key=f"sem.{slide_id}",
            **kwargs,
        )
        slides.append(slide)
        return slide

    add(
        "sys.cover",
        "cover",
        str(model.metadata["title"]),
        subtitle=str(model.metadata.get("subtitle", "")),
    )
    if len(model.sections) >= 2:
        add(
            "sys.agenda",
            "agenda",
            "目录",
            subtitle="\n".join(section.title for section in model.sections),
        )
    for section_index, section in enumerate(model.sections):
        add(section.id, "section", section.title, subtitle=section.subtitle)
        for source_slide_index, source_spec in enumerate(section.slides):
            source_slide_base = (
                f"/sections/{section_index}/slides/{source_slide_index}"
            )
            record = record_by_base[source_spec.id]
            split_specs = _structured_split_specs(source_spec, record)
            if len(split_specs) != len(record.fragments):
                raise ContractError("fragment split count drift")
            for planned, fragment in zip(
                split_specs,
                record.fragments,
                strict=True,
            ):
                spec = planned.spec
                slide = add(
                    fragment.slide_id,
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
                            "identity": slide.components[component_index].id,
                            "expected_paths": expected_component_paths,
                            "refs": slide.components[
                                component_index
                            ].source_refs,
                            "component_base": source_component_base,
                        }
                    )
    add(
        "sys.closing",
        "closing",
        str(model.closing.get("title", "谢谢")),
        subtitle=str(model.closing.get("subtitle", "")),
        notes=str(model.closing.get("notes", "")),
        source_refs=tuple(model.closing.get("source_refs", ())),
    )
    if model.legal:
        add("sys.legal", "legal", "法律声明")
    deck = KingdeeDeck(
        deck_id=model.deck_id,
        scenario="standard",
        metadata=_deck_metadata(model, coverage_targets),
        slides=tuple(slides),
        source_trace=model.source_trace,
        identity_version=1,
        fragment_partitions=envelope,
    )
    _validate_fragment_emission(deck, records)
    validate_structured_identity(deck)
    return deck


def plan_standard(model: StandardModel) -> KingdeeDeck:
    if model.identity_version is not None:
        if type(model.identity_version) is not int or model.identity_version != 1:
            raise ContractError("standard model identity capability is unsupported")
        return _plan_standard_structured(model)
    if model.deck_id or model.fragment_projection is not None:
        raise ContractError("legacy standard model contains structured identity residue")
    for section in model.sections:
        if section.id or any(slide.id for slide in section.slides):
            raise ContractError("legacy standard model contains structured identity residue")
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
    return KingdeeDeck(
        deck_id=str(model.metadata.get("deck_id", "kingdee-standard")),
        scenario="standard",
        metadata=_deck_metadata(model, coverage_targets),
        slides=tuple(slides),
        source_trace=model.source_trace,
    )
