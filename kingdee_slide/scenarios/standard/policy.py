from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Mapping
from typing import Any

from kingdee_slide.errors import ContractError
from kingdee_slide.ir import KingdeeDeck, validate_structured_identity
from kingdee_slide.source_registry import (
    is_safe_relative_source_file_name,
)
from kingdee_slide.validation.issues import Issue, ValidationReport

from .layout_contract import (
    has_mixed_statement,
    infer_standard_layout,
    layout_contract_error,
)
from .model import SourceRegistryEntry, StandardModel


SOURCE_ISSUE_CODES = frozenset(
    {
        "standard_source_trace_missing",
        "standard_source_trace_invalid",
        "standard_source_trace_uncovered",
        "standard_source_ref_missing",
    }
)
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
SOURCE_REGISTRY_KIND_ASSURANCE_V1 = {
    "rendered-source": frozenset({"rendered-source", "unverified"}),
    "example-source": frozenset({"unverified"}),
}


def _field_path_pointer(field_path: str) -> str:
    normalized = re.sub(r"\[(\d+)\]", r".\1", field_path.strip())
    segments = normalized.split(".")
    if not normalized or any(not segment for segment in segments):
        return ""
    return "/" + "/".join(
        segment.replace("~", "~0").replace("/", "~1")
        for segment in segments
    )


def _severity(model: StandardModel) -> str:
    return "fatal" if model.strict else "warning"


def _model_issue(
    model: StandardModel,
    code: str,
    message: str,
    *,
    slide_id: str | None = None,
    details: dict[str, Any] | None = None,
) -> Issue:
    return Issue(
        code,
        message,
        _severity(model),
        slide_id,
        details or {},
    )


def _registry_is_valid(entry: SourceRegistryEntry) -> bool:
    allowed_assurances = SOURCE_REGISTRY_KIND_ASSURANCE_V1.get(entry.kind)
    return bool(
        entry.id
        and is_safe_relative_source_file_name(entry.file_name)
        and SHA256_RE.fullmatch(entry.sha256)
        and allowed_assurances is not None
        and entry.assurance in allowed_assurances
    )


def _locator_is_valid(kind: str, locator: Any) -> bool:
    if kind == "rendered-source":
        return (
            isinstance(locator, dict)
            and isinstance(locator.get("page"), int)
            and not isinstance(locator.get("page"), bool)
            and locator["page"] >= 1
        )
    if isinstance(locator, str):
        return bool(locator.strip())
    return isinstance(locator, dict) and bool(locator)


def _trace_is_valid(
    trace: Any,
    metadata: Any,
    registry_entry: SourceRegistryEntry | None,
) -> bool:
    return bool(
        metadata is not None
        and metadata.explicit_id
        and metadata.explicit_verified
        and trace.verified
        and not trace.missing
        and trace.source_excerpt.strip()
        and metadata.field_pointer.startswith("/")
        and _field_path_pointer(trace.field_path) == metadata.field_pointer
        and registry_entry is not None
        and _registry_is_valid(registry_entry)
        and _locator_is_valid(registry_entry.kind, metadata.locator)
    )


def _json_pointer_leaf_paths(value: Any, base: str) -> tuple[str, ...]:
    if isinstance(value, dict):
        paths: list[str] = []
        for key, nested in value.items():
            if key == "id":
                continue
            escaped = str(key).replace("~", "~0").replace("/", "~1")
            paths.extend(_json_pointer_leaf_paths(nested, f"{base}/{escaped}"))
        return tuple(paths)
    if isinstance(value, list):
        paths = []
        for index, nested in enumerate(value):
            paths.extend(_json_pointer_leaf_paths(nested, f"{base}/{index}"))
        return tuple(paths)
    if value is None or (isinstance(value, str) and not value.strip()):
        return ()
    return (base,)


def _component_pointer_covers(
    pointer: str,
    expected_leaf: str,
    component_data_base: str,
) -> bool:
    """Allow a trace to cover one declared data field, never the whole component.

    A collection such as ``.../data/items`` is itself a visible fact field and
    may be copied or summarized as one source excerpt. The broader
    ``.../data`` or slide root remains too imprecise.
    """

    return pointer == expected_leaf or (
        pointer.startswith(f"{component_data_base}/")
        and expected_leaf.startswith(f"{pointer}/")
    )


def _source_issues(model: StandardModel) -> tuple[Issue, ...]:
    issues: list[Issue] = []
    severity = _severity(model)
    registry_by_id: dict[str, SourceRegistryEntry] = {}
    if not model.source_registry:
        issues.append(
            Issue(
                "standard_source_trace_invalid",
                "standard source_registry is required",
                severity,
            )
        )
    else:
        for entry in model.source_registry:
            if entry.id in registry_by_id:
                issues.append(
                    Issue(
                        "standard_source_trace_invalid",
                        f"duplicate source registry id: {entry.id or '<missing>'}",
                        severity,
                    )
                )
            registry_by_id[entry.id] = entry
            if not _registry_is_valid(entry):
                issues.append(
                    Issue(
                        "standard_source_trace_invalid",
                        f"invalid source registry entry: {entry.id or '<missing>'}",
                        severity,
                    )
                )

    if not model.source_trace:
        issues.append(
            Issue(
                "standard_source_trace_missing",
                "standard source_trace is required",
                severity,
            )
        )

    trace_counts = Counter(trace.id for trace in model.source_trace)
    duplicate_trace_ids = {
        trace_id for trace_id, count in trace_counts.items() if count > 1
    }
    for trace_id in sorted(duplicate_trace_ids):
        issues.append(
            Issue(
                "standard_source_trace_invalid",
                f"duplicate standard source trace id: {trace_id}",
                severity,
            )
        )
    trace_by_id = {trace.id: trace for trace in model.source_trace}
    metadata_by_id = {metadata.id: metadata for metadata in model.trace_metadata}
    valid_trace_ids: set[str] = set()
    for trace in model.source_trace:
        metadata = metadata_by_id.get(trace.id)
        registry_entry = (
            registry_by_id.get(metadata.source_id) if metadata is not None else None
        )
        valid = _trace_is_valid(trace, metadata, registry_entry)
        if valid and trace.id not in duplicate_trace_ids:
            valid_trace_ids.add(trace.id)
        else:
            issues.append(
                Issue(
                    "standard_source_trace_invalid",
                    f"invalid standard source trace: {trace.id}",
                    severity,
                )
            )

    for section_index, section in enumerate(model.sections):
        for slide_index, slide in enumerate(section.slides):
            slide_label = f"sections[{section_index}].slides[{slide_index}]"
            slide_refs = set(slide.source_refs)
            if not slide_refs:
                issues.append(
                    Issue(
                        "standard_source_ref_missing",
                        f"content slide has no source_refs: {slide_label}",
                        severity,
                    )
                )
            invalid_slide_refs = slide_refs - set(trace_by_id)
            if invalid_slide_refs:
                issues.append(
                    Issue(
                        "standard_source_ref_missing",
                        f"content slide references unknown traces: {slide_label}",
                        severity,
                        details={"source_refs": sorted(invalid_slide_refs)},
                    )
                )

            expected_slide_paths = [
                f"/sections/{section_index}/slides/{slide_index}/title"
            ]
            if slide.subtitle.strip():
                expected_slide_paths.append(
                    f"/sections/{section_index}/slides/{slide_index}/subtitle"
                )
            slide_trace_paths = {
                metadata_by_id[ref].field_pointer
                for ref in slide_refs & valid_trace_ids
                if ref in metadata_by_id
            }
            uncovered_slide_paths = set(expected_slide_paths) - slide_trace_paths
            if uncovered_slide_paths:
                issues.append(
                    Issue(
                        "standard_source_trace_uncovered",
                        f"content slide fields are not precisely covered: {slide_label}",
                        severity,
                        details={"field_pointers": sorted(uncovered_slide_paths)},
                    )
                )

            for component_index, component in enumerate(slide.components):
                component_label = f"{slide_label}.components[{component_index}]"
                component_refs = set(component.source_refs)
                if not component_refs:
                    issues.append(
                        Issue(
                            "standard_source_ref_missing",
                            f"component has no source_refs: {component_label}",
                            severity,
                        )
                    )
                invalid_component_refs = component_refs - set(trace_by_id)
                if invalid_component_refs:
                    issues.append(
                        Issue(
                            "standard_source_ref_missing",
                            f"component references unknown traces: {component_label}",
                            severity,
                            details={"source_refs": sorted(invalid_component_refs)},
                        )
                    )
                base = (
                    f"/sections/{section_index}/slides/{slide_index}"
                    f"/components/{component_index}/data"
                )
                expected_component_paths = set(
                    _json_pointer_leaf_paths(component.data, base)
                )
                component_trace_paths = {
                    metadata_by_id[ref].field_pointer
                    for ref in component_refs & valid_trace_ids
                    if ref in metadata_by_id
                }
                uncovered_component_paths = {
                    expected
                    for expected in expected_component_paths
                    if not any(
                        _component_pointer_covers(pointer, expected, base)
                        for pointer in component_trace_paths
                    )
                }
                if uncovered_component_paths:
                    issues.append(
                        Issue(
                            "standard_source_trace_uncovered",
                            f"component fields are not precisely covered: {component_label}",
                            severity,
                            details={
                                "field_pointers": sorted(uncovered_component_paths)
                            },
                        )
                    )
    return tuple(issues)


def source_trace_coverage(model: StandardModel) -> str:
    issues = _source_issues(model)
    if not model.source_trace and not any(
        slide.source_refs or any(component.source_refs for component in slide.components)
        for section in model.sections
        for slide in section.slides
    ):
        return "missing"
    return (
        "partial"
        if any(issue.code in SOURCE_ISSUE_CODES for issue in issues)
        else "complete"
    )


def source_trace_coverage_matrix(
    model: StandardModel,
    *,
    targets: Iterable[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    registry_by_id = {entry.id: entry for entry in model.source_registry}
    metadata_by_id = {metadata.id: metadata for metadata in model.trace_metadata}
    trace_counts = Counter(trace.id for trace in model.source_trace)
    duplicate_trace_ids = {
        trace_id for trace_id, count in trace_counts.items() if count > 1
    }
    valid_trace_ids = {
        trace.id
        for trace in model.source_trace
        if trace.id not in duplicate_trace_ids
        and _trace_is_valid(
            trace,
            metadata_by_id.get(trace.id),
            (
                registry_by_id.get(metadata_by_id[trace.id].source_id)
                if trace.id in metadata_by_id
                else None
            ),
        )
    }

    def entry(
        *,
        kind: str,
        identity: str,
        expected_paths: Iterable[str],
        refs: Iterable[str],
        component_base: str | None = None,
    ) -> dict[str, Any]:
        expected = sorted(set(expected_paths))
        reference_ids = set(refs)
        fields: list[dict[str, Any]] = []
        for field_pointer in expected:
            covering_trace_ids = sorted(
                trace_id
                for trace_id in reference_ids & valid_trace_ids
                if (
                    metadata_by_id[trace_id].field_pointer == field_pointer
                    or (
                        component_base is not None
                        and _component_pointer_covers(
                            metadata_by_id[trace_id].field_pointer,
                            field_pointer,
                            component_base,
                        )
                    )
                )
            )
            fields.append(
                {
                    "field_pointer": field_pointer,
                    "trace_ids": covering_trace_ids,
                    "source_ids": sorted(
                        {
                            metadata_by_id[trace_id].source_id
                            for trace_id in covering_trace_ids
                        }
                    ),
                    "result": "covered" if covering_trace_ids else "uncovered",
                }
            )
        complete = bool(reference_ids) and reference_ids <= valid_trace_ids and all(
            field["result"] == "covered" for field in fields
        )
        return {
            "kind": kind,
            "identity": identity,
            "expected_field_pointers": expected,
            "fields": fields,
            "result": "complete" if complete else "partial",
        }

    if targets is None:
        fallback_targets: list[dict[str, Any]] = []
        for section_index, section in enumerate(model.sections):
            for slide_index, slide in enumerate(section.slides):
                slide_identity = (
                    f"sections[{section_index}].slides[{slide_index}]"
                )
                expected_slide_paths = [
                    f"/sections/{section_index}/slides/{slide_index}/title"
                ]
                if slide.subtitle.strip():
                    expected_slide_paths.append(
                        f"/sections/{section_index}/slides/{slide_index}/subtitle"
                    )
                fallback_targets.append(
                    {
                        "kind": "slide",
                        "identity": slide_identity,
                        "expected_paths": expected_slide_paths,
                        "refs": slide.source_refs,
                    }
                )
                for component_index, component in enumerate(slide.components):
                    component_base = (
                        f"/sections/{section_index}/slides/{slide_index}"
                        f"/components/{component_index}/data"
                    )
                    fallback_targets.append(
                        {
                            "kind": "component",
                            "identity": (
                                f"{slide_identity}.components["
                                f"{component_index}]"
                            ),
                            "expected_paths": _json_pointer_leaf_paths(
                                component.data,
                                component_base,
                            ),
                            "refs": component.source_refs,
                            "component_base": component_base,
                        }
                    )
        targets = fallback_targets

    entries: list[dict[str, Any]] = []
    for target in targets:
        entries.append(
            entry(
                kind=str(target["kind"]),
                identity=str(target["identity"]),
                expected_paths=target["expected_paths"],
                refs=target["refs"],
                component_base=(
                    str(target["component_base"])
                    if target.get("component_base") is not None
                    else None
                ),
            )
        )
    source_result = source_trace_coverage(model)
    matrix_result = (
        source_result
        if source_result != "complete"
        else (
            "complete"
            if entries
            and all(value["result"] == "complete" for value in entries)
            else "partial"
        )
    )
    return {
        "schema_version": 1,
        "result": matrix_result,
        "entries": entries,
    }


def source_fact_assurance(model: StandardModel) -> str:
    if not model.source_registry or any(
        not _registry_is_valid(entry) for entry in model.source_registry
    ):
        return "unverified"
    assurances = {entry.assurance for entry in model.source_registry}
    if assurances == {"rendered-source"}:
        return "rendered-source"
    if assurances == {"primary-source-verified"}:
        return "primary-source-verified"
    return "unverified"


def _presentation_issues(
    model: StandardModel,
    deck: KingdeeDeck,
) -> Iterable[Issue]:
    contract = model.presentation_contract
    if contract is None:
        yield _model_issue(
            model,
            "standard_presentation_contract_missing",
            "standard presentation_contract is required",
        )
    else:
        valid_contract = bool(
            contract.audience
            and contract.objective
            and contract.decision_or_action
            and isinstance(contract.duration_minutes, int)
            and not isinstance(contract.duration_minutes, bool)
            and contract.duration_minutes > 0
            and isinstance(contract.target_slides, int)
            and not isinstance(contract.target_slides, bool)
            and contract.target_slides > 0
        )
        if not valid_contract:
            yield _model_issue(
                model,
                "standard_presentation_contract_invalid",
                "standard presentation_contract is incomplete or invalid",
            )
        elif (
            len(deck.slides) > contract.target_slides + 2
            and not contract.long_deck_reason
        ):
            yield _model_issue(
                model,
                "slide_budget_exceeded",
                (
                    f"planned {len(deck.slides)} slides exceeds target "
                    f"{contract.target_slides} by more than two"
                ),
            )

    for section_index, section in enumerate(model.sections):
        for slide_index, slide in enumerate(section.slides):
            slide_label = f"sections[{section_index}].slides[{slide_index}]"
            if slide.intent is None:
                yield _model_issue(
                    model,
                    "standard_slide_intent_missing",
                    f"content slide intent is required: {slide_label}",
                )
                continue
            available_refs = set(slide.source_refs)
            for component in slide.components:
                available_refs.update(component.source_refs)
            valid_intent = bool(
                slide.intent.evidence_refs
                and slide.intent.implication
                and set(slide.intent.evidence_refs).issubset(available_refs)
            )
            if not valid_intent:
                yield _model_issue(
                    model,
                    "standard_slide_intent_invalid",
                    f"content slide intent is incomplete or inconsistent: {slide_label}",
                )


def _layout_issues(model: StandardModel) -> Iterable[Issue]:
    content_ordinal = 0
    for section in model.sections:
        for spec in section.slides:
            content_ordinal += 1
            requested = spec.layout or infer_standard_layout("", spec.components)
            contract_error = layout_contract_error(requested, spec.components)
            if contract_error:
                yield _model_issue(
                    model,
                    "standard_layout_component_contract",
                    f"{requested}: {contract_error}",
                    slide_id=f"content-{content_ordinal:02d}",
                )
            if has_mixed_statement(spec.components):
                yield _model_issue(
                    model,
                    "statement_mixed_component",
                    "statement must be the only top-level component on its slide",
                    slide_id=f"content-{content_ordinal:02d}",
                )


def _equivalent_text_length(value: Any) -> int:
    return len("".join(str(value).split()))


def _content_budget_issues(model: StandardModel) -> Iterable[Issue]:
    content_ordinal = 0
    for section in model.sections:
        for spec in section.slides:
            content_ordinal += 1
            slide_id = f"content-{content_ordinal:02d}"
            for component in spec.components:
                if (
                    component.kind == "statement"
                    and _equivalent_text_length(component.data.get("text", "")) > 70
                ):
                    yield _model_issue(
                        model,
                        "statement_content_budget",
                        "statement exceeds 70 Chinese-equivalent characters",
                        slide_id=slide_id,
                    )
                if component.kind != "info-cards":
                    continue
                for item in component.data.get("items", []):
                    if not isinstance(item, dict):
                        continue
                    if _equivalent_text_length(item.get("title", "")) > 16:
                        yield _model_issue(
                            model,
                            "card_content_budget",
                            "info-card title exceeds 16 Chinese-equivalent characters",
                            slide_id=slide_id,
                        )
                    body = item.get("text", item.get("description", ""))
                    if _equivalent_text_length(body) > 60:
                        yield _model_issue(
                            model,
                            "card_content_budget",
                            "info-card body exceeds 60 Chinese-equivalent characters",
                            slide_id=slide_id,
                        )


def _deck_lint_issues(
    model: StandardModel,
    deck: KingdeeDeck,
) -> Iterable[Issue]:
    content = [slide for slide in deck.slides if slide.role == "content"]
    if len(content) < 8:
        return

    component_kinds = [
        component.kind for slide in content for component in slide.components
    ]
    if component_kinds:
        kind, count = Counter(component_kinds).most_common(1)[0]
        if count / len(component_kinds) > 0.60:
            yield _model_issue(
                model,
                "component_monoculture",
                (
                    f"{kind} represents {count}/{len(component_kinds)} "
                    "top-level components"
                ),
            )

    previous_signature: tuple[str, ...] | None = None
    run_length = 0
    previous_wide_single: bool = False
    wide_single_run_length = 0
    for slide in deck.slides:
        if slide.role == "section":
            previous_signature = None
            run_length = 0
            previous_wide_single = False
            wide_single_run_length = 0
            continue
        if slide.role != "content":
            continue
        signature = tuple(component.kind for component in slide.components)
        run_length = run_length + 1 if signature == previous_signature else 1
        previous_signature = signature
        if run_length == 3:
            yield _model_issue(
                model,
                "repeated_component_signature",
                "three consecutive content slides use the same component signature",
                slide_id=slide.id,
            )

        # `wide` layout is only ever produced for single-top-level-component
        # slides (see infer_standard_layout). Consecutive `wide` slides read
        # as the same visual beat to a viewer even when the component *kind*
        # differs (e.g. info-cards -> process -> process): all three render
        # as a centered title with one block underneath and no layout
        # contrast. The exact-signature check above misses this because a
        # kind change (info-cards -> process) resets its run counter, even
        # though the surrounding slides still repeat the same skeleton.
        is_wide_single = slide.layout == "wide" and len(slide.components) <= 1
        wide_single_run_length = (
            wide_single_run_length + 1
            if is_wide_single and previous_wide_single
            else (1 if is_wide_single else 0)
        )
        previous_wide_single = is_wide_single
        if wide_single_run_length == 3:
            yield _model_issue(
                model,
                "repeated_component_signature",
                (
                    "three consecutive content slides use the wide "
                    "single-component skeleton, even though component kinds "
                    "differ; vary layout (two-column/grid) or add contrast "
                    "so the slides do not read as identical"
                ),
                slide_id=slide.id,
            )

    if len(content) >= 12:
        section_lengths: list[int] = []
        current = 0
        for slide in deck.slides:
            if slide.role == "section":
                if current:
                    section_lengths.append(current)
                current = 0
            elif slide.role == "content":
                current += 1
        if current:
            section_lengths.append(current)
        for index, count in enumerate(section_lengths, start=1):
            if count < 3:
                yield _model_issue(
                    model,
                    "section_fragmentation",
                    f"section {index} contains only {count} content slides",
                )


def validate_standard(
    model: StandardModel | None,
    deck: KingdeeDeck,
) -> ValidationReport:
    if (
        model is not None
        and type(model.identity_version) is int
        and model.identity_version == 1
        and (
            type(deck.identity_version) is not int
            or deck.identity_version != 1
            or deck.fragment_partitions is None
        )
    ):
        raise ContractError(
            "structured standard model requires identity_version=1 deck"
        )
    if deck.identity_version is not None or deck.fragment_partitions is not None:
        validate_structured_identity(deck)
    issues: list[Issue] = []
    if deck.scenario != "standard":
        issues.append(
            Issue("scenario_identity", "standard planner produced wrong scenario")
        )
    section_count = (
        len(model.sections)
        if model is not None
        else sum(1 for slide in deck.slides if slide.role == "section")
    )
    agenda_count = sum(1 for slide in deck.slides if slide.role == "agenda")
    expected_agenda = 1 if section_count >= 2 else 0
    if agenda_count != expected_agenda:
        issues.append(
            Issue("standard_agenda_policy", "agenda does not match section count")
        )
    if deck.slides and deck.slides[0].components:
        issues.append(
            Issue(
                "standard_cover_components",
                "standard cover must have no components",
            )
        )

    if model is None:
        for slide in deck.slides:
            if (
                slide.role == "content"
                and len(slide.components) <= 1
                and slide.layout in {"two-column", "grid"}
            ):
                issues.append(
                    Issue(
                        "standard_content_layout_empty_slot",
                        "single-component content must not use a multi-column layout",
                        slide_id=slide.id,
                    )
                )
    else:
        issues.extend(_presentation_issues(model, deck))
        issues.extend(_layout_issues(model))
        issues.extend(_content_budget_issues(model))
        issues.extend(_deck_lint_issues(model, deck))
        issues.extend(_source_issues(model))

    closings = [slide for slide in deck.slides if slide.role == "closing"]
    closing = closings[0] if len(closings) == 1 else None
    if model is not None and model.closing != {}:
        issues.append(
            Issue(
                "standard_closing_model",
                "standard normalized closing must be an empty object",
            )
        )
    if len(closings) != 1:
        issues.append(
            Issue(
                "standard_closing_template",
                "standard deck must contain exactly one locked template closing",
            )
        )
    elif (
        closing.title != "谢谢"
        or closing.subtitle
        or closing.notes
        or closing.source_refs
        or closing.components
        or closing.layout
    ):
        issues.append(
            Issue(
                "standard_closing_template",
                "standard closing must equal the locked template",
            )
        )
    legal = [slide for slide in deck.slides if slide.role == "legal"]
    if any(slide.components for slide in legal):
        issues.append(
            Issue(
                "standard_legal_components",
                "standard legal page must have no components",
            )
        )
    report = ValidationReport(tuple(issues))
    return model.normalization_report.merge(report) if model is not None else report


__all__ = [
    "SOURCE_ISSUE_CODES",
    "source_fact_assurance",
    "source_trace_coverage",
    "source_trace_coverage_matrix",
    "validate_standard",
]
