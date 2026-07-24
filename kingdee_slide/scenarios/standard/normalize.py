from __future__ import annotations

from typing import Any, Mapping

from kingdee_slide.errors import ContractError
from kingdee_slide.brand.classification import normalize_classification
from kingdee_slide.brand.contract import resolve_brand
from kingdee_slide.ir import Component, SourceTrace

from .model import StandardModel, StandardSection, StandardSlideSpec


def _normalize_source_trace(raw: Mapping[str, Any]) -> SourceTrace:
    trace = dict(raw)
    if trace.get("transform") == "condense":
        trace["transform"] = "summarize"
        trace["legacy_transform"] = "condense"
    return SourceTrace.from_dict(trace)


def normalize_standard(
    raw: Mapping[str, Any],
    source_context: Mapping[str, Any] | None = None,
) -> StandardModel:
    metadata, classification_report = normalize_classification(
        dict(raw.get("metadata", {}))
    )
    if not str(metadata.get("title", "")).strip():
        raise ContractError("standard metadata.title is required")
    brand = resolve_brand(str(metadata.get("brand_profile") or "") or None)
    metadata["brand_profile"] = brand.id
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
            )
        )
    legal = raw.get("legal", brand.id == "group-standard-2024")
    if not isinstance(legal, bool):
        raise ContractError("standard legal must be a boolean")
    return StandardModel(
        metadata=metadata,
        sections=tuple(sections),
        closing=dict(raw.get("closing", {})),
        legal=legal,
        source_trace=tuple(
            _normalize_source_trace(trace) for trace in raw.get("source_trace", [])
        ),
        normalization_report=classification_report,
    )
