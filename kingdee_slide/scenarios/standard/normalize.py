from __future__ import annotations

from typing import Any, Mapping

from kingdee_slide.errors import ContractError
from kingdee_slide.brand.classification import normalize_classification
from kingdee_slide.brand.contract import resolve_brand
from kingdee_slide.ir import Component, SourceTrace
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
    normalized_traces = tuple(
        _normalize_source_trace(trace, index)
        for index, trace in enumerate(raw.get("source_trace", []))
    )
    return StandardModel(
        metadata=metadata,
        sections=tuple(sections),
        closing=dict(raw.get("closing", {})),
        legal=legal,
        source_trace=tuple(trace for trace, _ in normalized_traces),
        normalization_report=classification_report.merge(identity_report),
        presentation_contract=_normalize_presentation_contract(
            raw.get("presentation_contract")
        ),
        source_registry=_normalize_source_registry(raw.get("source_registry")),
        trace_metadata=tuple(metadata for _, metadata in normalized_traces),
        strict=strict,
    )
