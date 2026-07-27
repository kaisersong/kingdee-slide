from __future__ import annotations

import unicodedata
from typing import Any, Mapping

from kingdee_slide.errors import ContractError
from kingdee_slide.brand.classification import normalize_classification
from kingdee_slide.brand.contract import resolve_brand
from kingdee_slide.fragmentation import (
    FragmentCandidateProjection,
    FragmentFamilyCandidate,
    FragmentMemberCandidate,
    validate_user_identity_seed,
)
from kingdee_slide.ir import (
    COMPONENT_COLLECTION_FIELDS,
    Component,
    SourceTrace,
    parse_identity_capability,
)
from kingdee_slide.validation.issues import Issue, ValidationReport

from .model import (
    PresentationContract,
    SourceRegistryEntry,
    StandardModel,
    StandardSection,
    StandardSlideIntent,
    StandardSlideSpec,
    StandardTraceMetadata,
)


def _require_raw_mapping(value: Any, path: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ContractError(f"{path} must be an object")
    return value


def _require_raw_list(value: Any, path: str) -> list[Any]:
    if not isinstance(value, list):
        raise ContractError(f"{path} must be an array")
    return value


def _validate_comparison_closed_union(
    data: Mapping[str, Any],
    data_path: str,
) -> tuple[Mapping[str, Any], ...] | None:
    data_keys = set(data)
    if data_keys == {"items"}:
        items = _require_raw_list(data["items"], f"{data_path}.items")
        if not items:
            raise ContractError(f"{data_path}.items must be non-empty")
        return tuple(
            _require_raw_mapping(item, f"{data_path}.items[{index}]")
            for index, item in enumerate(items)
        )
    if data_keys != {"left", "right"}:
        raise ContractError(
            f"{data_path} comparison must be exactly non-empty items or "
            "complete left/right"
        )
    for side_name in ("left", "right"):
        side_path = f"{data_path}.{side_name}"
        side = _require_raw_mapping(data[side_name], side_path)
        title = side.get("title")
        if not isinstance(title, str) or not title.strip():
            raise ContractError(f"{side_path}.title must be non-empty")
        text_fields = [key for key in ("text", "description") if key in side]
        if not text_fields:
            raise ContractError(f"{side_path} requires text or description")
        for key in text_fields:
            value = side[key]
            if not isinstance(value, str) or not value.strip():
                raise ContractError(f"{side_path}.{key} must be non-empty")
    return None


def _validate_standard_identity_v1_raw(raw: Mapping[str, Any]) -> None:
    identities: dict[str, str] = {}

    def register(value: Any, path: str) -> str:
        seed = validate_user_identity_seed(value, path)
        first_path = identities.get(seed)
        if first_path is not None:
            raise ContractError(
                f"duplicate user identity {seed!r}: "
                f"{path} conflicts with {first_path}"
            )
        identities[seed] = path
        return seed

    metadata = _require_raw_mapping(raw.get("metadata"), "$.metadata")
    if "classification" in metadata and "confidentiality" in metadata:
        raise ContractError(
            "$.metadata identity-v1 cannot contain both classification and confidentiality"
        )
    register(metadata.get("deck_id"), "$.metadata.deck_id")
    sections = _require_raw_list(raw.get("sections"), "$.sections")
    for section_index, raw_section_value in enumerate(sections):
        section_path = f"$.sections[{section_index}]"
        raw_section = _require_raw_mapping(raw_section_value, section_path)
        register(raw_section.get("id"), f"{section_path}.id")
        slides = _require_raw_list(raw_section.get("slides"), f"{section_path}.slides")
        for slide_index, raw_slide_value in enumerate(slides):
            slide_path = f"{section_path}.slides[{slide_index}]"
            raw_slide = _require_raw_mapping(raw_slide_value, slide_path)
            register(raw_slide.get("id"), f"{slide_path}.id")
            components = _require_raw_list(
                raw_slide.get("components"),
                f"{slide_path}.components",
            )
            for component_index, raw_component_value in enumerate(components):
                component_path = f"{slide_path}.components[{component_index}]"
                raw_component = _require_raw_mapping(
                    raw_component_value,
                    component_path,
                )
                register(raw_component.get("id"), f"{component_path}.id")
                kind = raw_component.get("kind")
                if kind == "simple-table":
                    raise ContractError(
                        "structured identity does not support simple-table at "
                        f"{component_path}.kind"
                    )
                collection_fields = (
                    COMPONENT_COLLECTION_FIELDS.get(kind, ())
                    if isinstance(kind, str)
                    else ()
                )
                if not collection_fields:
                    continue
                data = _require_raw_mapping(
                    raw_component.get("data"),
                    f"{component_path}.data",
                )
                if kind == "comparison":
                    items = _validate_comparison_closed_union(
                        data,
                        f"{component_path}.data",
                    )
                    if items is not None:
                        for item_index, raw_item in enumerate(items):
                            item_path = f"{component_path}.data.items[{item_index}]"
                            register(raw_item.get("id"), f"{item_path}.id")
                    continue
                for field_name in collection_fields:
                    if field_name not in data:
                        raise ContractError(
                            f"{component_path}.data.{field_name} is required"
                        )
                    items = _require_raw_list(
                        data[field_name],
                        f"{component_path}.data.{field_name}",
                    )
                    if not items:
                        raise ContractError(
                            f"{component_path}.data.{field_name} must be non-empty"
                        )
                    for item_index, raw_item_value in enumerate(items):
                        item_path = (
                            f"{component_path}.data.{field_name}[{item_index}]"
                        )
                        raw_item = _require_raw_mapping(
                            raw_item_value,
                            item_path,
                        )
                        register(raw_item.get("id"), f"{item_path}.id")

    traces = _require_raw_list(raw.get("source_trace", []), "$.source_trace")
    for trace_index, raw_trace_value in enumerate(traces):
        trace_path = f"$.source_trace[{trace_index}]"
        raw_trace = _require_raw_mapping(raw_trace_value, trace_path)
        register(raw_trace.get("id"), f"{trace_path}.id")


def _normalized_text_chars(value: str, path: str) -> int:
    if not isinstance(value, str):
        raise ContractError(f"{path} must be a normalized typed string")
    normalized_newlines = value.replace("\r\n", "\n").replace("\r", "\n")
    if any(0xD800 <= ord(character) <= 0xDFFF for character in normalized_newlines):
        raise ContractError(f"{path} contains a lone surrogate")
    return len(unicodedata.normalize("NFC", normalized_newlines))


def _typed_density_text(value: Any, path: str) -> str:
    if isinstance(value, str):
        return value
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, Mapping):
        return "\n".join(
            _typed_density_text(value[key], f"{path}.{key}")
            for key in sorted(value)
            if key != "id"
        )
    if isinstance(value, list):
        return "\n".join(
            _typed_density_text(item, f"{path}[{index}]")
            for index, item in enumerate(value)
        )
    raise ContractError(f"{path} is outside the normalized typed value domain")


def _standard_fragment_projection(
    sections: tuple[StandardSection, ...],
) -> FragmentCandidateProjection:
    families: list[FragmentFamilyCandidate] = []
    for section_index, section in enumerate(sections):
        validate_user_identity_seed(section.id, f"sections[{section_index}].id")
        for slide_index, slide in enumerate(section.slides):
            slide_path = f"sections[{section_index}].slides[{slide_index}]"
            validate_user_identity_seed(slide.id, f"{slide_path}.id")
            for component_index, component in enumerate(slide.components):
                component_path = f"{slide_path}.components[{component_index}]"
                validate_user_identity_seed(component.id, f"{component_path}.id")
                Component(
                    kind=component.kind,
                    data=component.data,
                    source_refs=component.source_refs,
                    id=component.id,
                )
            collection_component = (
                slide.components[0]
                if len(slide.components) == 1
                and slide.components[0].kind in COMPONENT_COLLECTION_FIELDS
                else None
            )
            collection_field = (
                COMPONENT_COLLECTION_FIELDS[collection_component.kind][0]
                if collection_component is not None
                else None
            )
            if (
                collection_component is not None
                and collection_field is not None
                and isinstance(
                    collection_component.data.get(collection_field),
                    list,
                )
            ):
                component = collection_component
                field_name = collection_field
                raw_items = component.data[field_name]
                members = tuple(
                    FragmentMemberCandidate(
                        member_id=validate_user_identity_seed(
                            item.get("id") if isinstance(item, Mapping) else None,
                            (
                                f"{slide_path}.components[0].data."
                                f"{field_name}[{index}].id"
                            ),
                        ),
                        member_kind="item",
                        weight_facts=(
                            ("member_count", 1),
                            (
                                "text_chars",
                                _normalized_text_chars(
                                    _typed_density_text(
                                        item,
                                        (
                                            f"slide[{slide.id}].component"
                                            f"[{component.id}].{field_name}[{index}]"
                                        ),
                                    ),
                                    (
                                        f"slide[{slide.id}].component"
                                        f"[{component.id}].{field_name}[{index}]"
                                    ),
                                ),
                            ),
                        ),
                    )
                    for index, item in enumerate(raw_items)
                )
                family = FragmentFamilyCandidate(
                    family_key=slide.id,
                    family_kind="single-collection",
                    base_slide_id=slide.id,
                    base_component_id=component.id,
                    members=members,
                )
            else:
                family = FragmentFamilyCandidate(
                    family_key=slide.id,
                    family_kind="multi-component",
                    base_slide_id=slide.id,
                    base_component_id=None,
                    members=tuple(
                        FragmentMemberCandidate(
                            member_id=component.id,
                            member_kind="component",
                            weight_facts=(("member_count", 1),),
                        )
                        for component in slide.components
                    ),
                )
            families.append(family)
    return FragmentCandidateProjection(
        version=1,
        scenario="standard",
        families=tuple(sorted(families, key=lambda family: family.family_key)),
    )


def validate_standard_identity_v1_model(
    model: StandardModel,
) -> FragmentCandidateProjection:
    """Validate the mutable current model before structured planning consumes it."""

    identities: dict[str, str] = {}

    def register(value: Any, path: str) -> None:
        identity = validate_user_identity_seed(value, path)
        first_path = identities.get(identity)
        if first_path is not None:
            raise ContractError(
                f"duplicate current identity {identity!r}: "
                f"{path} conflicts with {first_path}"
            )
        identities[identity] = path

    if not isinstance(model.metadata, Mapping):
        raise ContractError("metadata must be an object")
    if model.deck_id != model.metadata.get("deck_id"):
        raise ContractError("model.deck_id must exactly match metadata.deck_id")
    register(model.deck_id, "deck_id")

    if not isinstance(model.sections, tuple) or not model.sections:
        raise ContractError("sections must be a non-empty tuple")
    for section_index, section in enumerate(model.sections):
        section_path = f"sections[{section_index}]"
        if not isinstance(section, StandardSection):
            raise ContractError(f"{section_path} must be a StandardSection")
        register(section.id, f"{section_path}.id")
        if not isinstance(section.slides, tuple) or not section.slides:
            raise ContractError(f"{section_path}.slides must be a non-empty tuple")
        for slide_index, slide in enumerate(section.slides):
            slide_path = f"{section_path}.slides[{slide_index}]"
            if not isinstance(slide, StandardSlideSpec):
                raise ContractError(f"{slide_path} must be a StandardSlideSpec")
            register(slide.id, f"{slide_path}.id")
            if not isinstance(slide.components, tuple) or not slide.components:
                raise ContractError(
                    f"{slide_path}.components must be a non-empty tuple"
                )
            for component_index, component in enumerate(slide.components):
                component_path = f"{slide_path}.components[{component_index}]"
                if not isinstance(component, Component):
                    raise ContractError(f"{component_path} must be a Component")
                register(component.id, f"{component_path}.id")
                data_path = f"{component_path}.data"
                if not isinstance(component.data, Mapping):
                    raise ContractError(f"{data_path} must be an object")
                try:
                    Component(
                        kind=component.kind,
                        data=dict(component.data),
                        source_refs=component.source_refs,
                        id=component.id,
                    )
                except (ContractError, KeyError, TypeError, ValueError) as exc:
                    raise ContractError(f"{data_path} is invalid: {exc}") from exc
                if component.kind == "comparison":
                    items = _validate_comparison_closed_union(
                        component.data,
                        data_path,
                    )
                    if items is not None:
                        for item_index, item in enumerate(items):
                            item_path = f"{data_path}.items[{item_index}]"
                            register(item.get("id"), f"{item_path}.id")
                    continue
                for field_name in COMPONENT_COLLECTION_FIELDS.get(component.kind, ()):
                    items = component.data.get(field_name)
                    if not isinstance(items, list):
                        raise ContractError(f"{data_path}.{field_name} must be an array")
                    for item_index, item in enumerate(items):
                        item_path = f"{data_path}.{field_name}[{item_index}]"
                        if not isinstance(item, Mapping):
                            raise ContractError(f"{item_path} must be an object")
                        register(item.get("id"), f"{item_path}.id")

    if not isinstance(model.source_trace, tuple):
        raise ContractError("source_trace must be a tuple")
    for trace_index, trace in enumerate(model.source_trace):
        trace_path = f"source_trace[{trace_index}]"
        if not isinstance(trace, SourceTrace):
            raise ContractError(f"{trace_path} must be a SourceTrace")
        try:
            normalized_trace = SourceTrace.from_dict(trace.to_dict())
        except (ContractError, KeyError, TypeError, ValueError, AttributeError) as exc:
            raise ContractError(f"{trace_path} is invalid: {exc}") from exc
        if normalized_trace != trace:
            raise ContractError(f"{trace_path} must exactly match SourceTrace contract")
        register(normalized_trace.id, f"{trace_path}.id")

    return _standard_fragment_projection(model.sections)


def _normalize_source_trace(
    raw: Mapping[str, Any],
    index: int,
) -> tuple[SourceTrace, StandardTraceMetadata]:
    trace = dict(raw)
    if trace.get("transform") == "condense":
        trace["transform"] = "summarize"
        trace["legacy_transform"] = "condense"
    explicit_id = bool(str(trace.get("id", "")).strip())
    trace["id"] = str(trace.get("id", "")).strip() or f"standard-trace-{index + 1:03d}"
    normalized = SourceTrace.from_dict(trace)
    return normalized, StandardTraceMetadata(
        id=normalized.id,
        explicit_id=explicit_id,
        explicit_verified="verified" in raw,
        field_pointer=str(raw.get("field_pointer", "")).strip(),
        source_id=str(raw.get("source_id", "")).strip(),
        locator=raw.get("locator"),
    )


def _normalize_presentation_contract(
    raw: Any,
) -> PresentationContract | None:
    if not isinstance(raw, Mapping):
        return None
    return PresentationContract(
        audience=str(raw.get("audience", "")).strip(),
        objective=str(raw.get("objective", "")).strip(),
        decision_or_action=str(raw.get("decision_or_action", "")).strip(),
        duration_minutes=raw.get("duration_minutes", 0),
        target_slides=raw.get("target_slides", 0),
        long_deck_reason=str(raw.get("long_deck_reason", "")).strip(),
    )


def _normalize_intent(raw: Any) -> StandardSlideIntent | None:
    if not isinstance(raw, Mapping):
        return None
    evidence_refs = raw.get("evidence_refs", [])
    return StandardSlideIntent(
        evidence_refs=tuple(
            str(ref) for ref in evidence_refs if str(ref).strip()
        )
        if isinstance(evidence_refs, list)
        else (),
        implication=str(raw.get("implication", "")).strip(),
        keep_reason=str(raw.get("keep_reason", "")).strip(),
    )


def _normalize_source_registry(raw: Any) -> tuple[SourceRegistryEntry, ...]:
    if not isinstance(raw, list):
        return ()
    return tuple(
        SourceRegistryEntry(
            id=str(entry.get("id", "")).strip(),
            kind=str(entry.get("kind", "")).strip(),
            file_name=str(entry.get("file_name", "")).strip(),
            sha256=str(entry.get("sha256", "")).strip().lower(),
            assurance=str(entry.get("assurance", "")).strip(),
        )
        for entry in raw
        if isinstance(entry, Mapping)
    )


def normalize_standard(
    raw: Mapping[str, Any],
    source_context: Mapping[str, Any] | None = None,
    *,
    strict: bool = False,
) -> StandardModel:
    identity_version = parse_identity_capability(raw, path="$")
    raw_metadata = raw.get("metadata", {})
    if isinstance(raw_metadata, Mapping) and "year" in raw_metadata:
        raise ContractError("standard metadata.year is not supported")
    if identity_version == 1:
        _validate_standard_identity_v1_raw(raw)
    closing = raw.get("closing", {})
    if not isinstance(closing, Mapping) or closing:
        raise ContractError("standard closing must be absent or an empty object")
    metadata, classification_report = normalize_classification(
        dict(raw.get("metadata", {}))
    )
    if not str(metadata.get("title", "")).strip():
        raise ContractError("standard metadata.title is required")
    brand = resolve_brand(str(metadata.get("brand_profile") or "") or None)
    metadata["brand_profile"] = brand.id
    speaker = str(metadata.get("speaker", "")).strip()
    department = str(metadata.get("department", "")).strip()
    identity_report = ValidationReport()
    if speaker and department and speaker == department:
        metadata.pop("speaker", None)
        identity_report = ValidationReport(
            (
                Issue(
                    "cover_identity_duplicate",
                    "speaker duplicates department and is rendered once",
                    "warning",
                ),
            )
        )
    raw_sections = raw.get("sections", [])
    if not isinstance(raw_sections, list) or not raw_sections:
        raise ContractError("standard sections must not be empty")

    sections: list[StandardSection] = []
    for raw_section in raw_sections:
        title = str(raw_section.get("title", "")).strip()
        if not title:
            raise ContractError("standard section title is required")
        raw_slides = raw_section.get("slides", [])
        if not isinstance(raw_slides, list) or not raw_slides:
            raise ContractError(f"standard section has no slides: {title}")
        slides = tuple(
            StandardSlideSpec(
                title=str(raw_slide.get("title", "")).strip(),
                subtitle=str(raw_slide.get("subtitle", "")).strip(),
                layout=str(raw_slide.get("layout", "")).strip(),
                components=tuple(
                    Component.from_dict(component)
                    for component in raw_slide.get("components", [])
                ),
                notes=str(raw_slide.get("notes", "")),
                source_refs=tuple(str(ref) for ref in raw_slide.get("source_refs", [])),
                intent=_normalize_intent(raw_slide.get("intent")),
                id=(
                    raw_slide["id"]
                    if identity_version == 1
                    else ""
                ),
            )
            for raw_slide in raw_slides
        )
        if any(not slide.title for slide in slides):
            raise ContractError(f"standard content slide title is required: {title}")
        sections.append(
            StandardSection(
                title=title,
                subtitle=str(raw_section.get("subtitle", "")).strip(),
                slides=slides,
                id=(
                    raw_section["id"]
                    if identity_version == 1
                    else ""
                ),
            )
        )
    legal = raw.get("legal", brand.id == "group-standard-2024")
    if not isinstance(legal, bool):
        raise ContractError("standard legal must be a boolean")
    normalized_traces = tuple(
        _normalize_source_trace(trace, index)
        for index, trace in enumerate(raw.get("source_trace", []))
    )
    normalized_sections = tuple(sections)
    return StandardModel(
        metadata=metadata,
        sections=normalized_sections,
        closing={},
        legal=legal,
        source_trace=tuple(trace for trace, _ in normalized_traces),
        normalization_report=classification_report.merge(identity_report),
        presentation_contract=_normalize_presentation_contract(
            raw.get("presentation_contract")
        ),
        source_registry=_normalize_source_registry(raw.get("source_registry")),
        trace_metadata=tuple(metadata for _, metadata in normalized_traces),
        strict=strict,
        identity_version=identity_version,
        deck_id=(
            metadata["deck_id"]
            if identity_version == 1
            else ""
        ),
        fragment_projection=(
            _standard_fragment_projection(normalized_sections)
            if identity_version == 1
            else None
        ),
    )
