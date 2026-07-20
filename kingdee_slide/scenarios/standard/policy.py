from __future__ import annotations

from kingdee_slide.ir import KingdeeDeck
from kingdee_slide.validation.issues import Issue, ValidationReport

from .model import StandardModel


def validate_standard(
    model: StandardModel | None,
    deck: KingdeeDeck,
) -> ValidationReport:
    issues: list[Issue] = []
    if deck.scenario != "standard":
        issues.append(Issue("scenario_identity", "standard planner produced wrong scenario"))
    section_count = len(model.sections) if model is not None else sum(
        1 for slide in deck.slides if slide.role == "section"
    )
    agenda_count = sum(1 for slide in deck.slides if slide.role == "agenda")
    expected_agenda = 1 if section_count >= 2 else 0
    if agenda_count != expected_agenda:
        issues.append(Issue("standard_agenda_policy", "agenda does not match section count"))
    if deck.slides and deck.slides[0].components:
        issues.append(Issue("standard_cover_components", "standard cover must have no components"))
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
    closing = next((slide for slide in reversed(deck.slides) if slide.role == "closing"), None)
    if closing is not None and closing.components:
        issues.append(Issue("standard_closing_components", "standard closing must have no components"))
    legal = [slide for slide in deck.slides if slide.role == "legal"]
    if any(slide.components for slide in legal):
        issues.append(Issue("standard_legal_components", "standard legal page must have no components"))
    report = ValidationReport(tuple(issues))
    return model.normalization_report.merge(report) if model is not None else report
