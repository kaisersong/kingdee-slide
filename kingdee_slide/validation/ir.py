from __future__ import annotations

from dataclasses import dataclass

from kingdee_slide.brand.contract import KINGDEE_BRAND
from kingdee_slide.errors import ContractError
from kingdee_slide.ir import KingdeeDeck

from .issues import Issue, ValidationReport
from .cover_text import validate_cover_text


@dataclass(frozen=True, init=False)
class ValidatedDeck:
    deck: KingdeeDeck
    report: ValidationReport

    def __init__(self, deck: KingdeeDeck, report: ValidationReport, token: object) -> None:
        if token is not _VALIDATION_TOKEN:
            raise TypeError("ValidatedDeck can only be created by validate_deck_or_raise")
        object.__setattr__(self, "deck", deck)
        object.__setattr__(self, "report", report)


_VALIDATION_TOKEN = object()


def validate_deck(deck: KingdeeDeck) -> ValidationReport:
    issues: list[Issue] = []
    if not deck.scenario.strip():
        issues.append(Issue("scenario_missing", "deck scenario is required"))
    if not deck.slides:
        issues.append(Issue("slides_missing", "deck must contain slides"))
        return ValidationReport(tuple(issues))
    if deck.slides[0].role != "cover":
        issues.append(Issue("cover_missing", "first slide must be cover", slide_id=deck.slides[0].id))
    if deck.slides[-1].role != "closing":
        issues.append(
            Issue("closing_missing", "last slide must be closing", slide_id=deck.slides[-1].id)
        )
    for slide in deck.slides:
        if not slide.title.strip():
            issues.append(Issue("title_missing", "slide title is required", slide_id=slide.id))
        allowed = KINGDEE_BRAND.allowed_components[slide.role]
        for component in slide.components:
            if component.kind not in allowed:
                issues.append(
                    Issue(
                        f"{slide.role}_forbidden_component:{component.kind}",
                        f"{component.kind} is not allowed on {slide.role}",
                        slide_id=slide.id,
                    )
                )
        if slide.role == "cover":
            fields = {
                "title": slide.title,
                "subtitle": slide.subtitle or deck.metadata.get("subtitle", ""),
                **{
                    field: deck.metadata.get(field, "")
                    for field in KINGDEE_BRAND.cover_identity_fields
                    if field not in {"title", "subtitle"}
                },
            }
            for field, message in validate_cover_text(fields):
                issues.append(
                    Issue(
                        "cover_kpi_text",
                        f"cover field {field} contains KPI or list text: {message}",
                        slide_id=slide.id,
                    )
                )
    for trace in deck.source_trace:
        if not trace.verified:
            issues.append(
                Issue(
                    "source_unverified",
                    f"source trace is not verified: {trace.id}",
                    "warning",
                )
            )
        if trace.missing:
            issues.append(
                Issue(
                    "source_missing",
                    f"source field is explicitly missing: {trace.id}",
                    "warning",
                )
            )
    return ValidationReport(tuple(issues))


def validate_deck_or_raise(
    deck: KingdeeDeck,
    scenario_report: ValidationReport | None = None,
    escalate_codes: set[str] | None = None,
) -> ValidatedDeck:
    report = validate_deck(deck)
    if scenario_report is not None:
        report = scenario_report.merge(report)
    if escalate_codes:
        report = report.escalate(escalate_codes)
    if not report.ok:
        details = ", ".join(issue.code for issue in report.fatal)
        raise ContractError(f"deck validation failed: {details}")
    return ValidatedDeck(deck, report, _VALIDATION_TOKEN)
