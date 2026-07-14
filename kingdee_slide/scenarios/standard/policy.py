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
    if deck.slides and deck.slides[-1].components:
        issues.append(Issue("standard_closing_components", "standard closing must have no components"))
    return ValidationReport(tuple(issues))
