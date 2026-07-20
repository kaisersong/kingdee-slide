from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any

from kingdee_slide.brand.classification import normalize_classification
from kingdee_slide.brand.contract import DEFAULT_BRAND, resolve_brand
from kingdee_slide.errors import ContractError
from kingdee_slide.ir import KingdeeDeck

from .issues import Issue, ValidationReport
from .cover_text import validate_cover_text


@dataclass(frozen=True, init=False)
class ValidatedDeck:
    _payload: str
    _digest: str
    report: ValidationReport
    scenario_id: str

    def __init__(
        self,
        deck: KingdeeDeck,
        report: ValidationReport,
        scenario_id: str,
        token: object,
    ) -> None:
        if token is not _VALIDATION_TOKEN:
            raise TypeError("ValidatedDeck can only be created by validate_deck_or_raise")
        payload = json.dumps(
            deck.to_dict(),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        object.__setattr__(self, "_payload", payload)
        object.__setattr__(self, "_digest", hashlib.sha256(payload.encode("utf-8")).hexdigest())
        object.__setattr__(self, "report", report)
        object.__setattr__(self, "scenario_id", scenario_id)

    @property
    def deck(self) -> KingdeeDeck:
        payload: dict[str, Any] = json.loads(self._payload)
        return KingdeeDeck.from_dict(payload)

    @property
    def digest(self) -> str:
        return self._digest


_VALIDATION_TOKEN = object()


def validate_deck(deck: KingdeeDeck) -> ValidationReport:
    issues: list[Issue] = []
    try:
        brand = resolve_brand(str(deck.metadata.get("brand_profile") or "") or None)
    except ContractError as exc:
        issues.append(Issue("brand_profile_unknown", str(exc)))
        brand = DEFAULT_BRAND
    try:
        metadata, classification_report = normalize_classification(deck.metadata)
        issues.extend(classification_report.issues)
    except ContractError as exc:
        issues.append(Issue("classification_invalid", str(exc)))
        metadata = dict(deck.metadata)
    if not deck.scenario.strip():
        issues.append(Issue("scenario_missing", "deck scenario is required"))
    if not deck.slides:
        issues.append(Issue("slides_missing", "deck must contain slides"))
        return ValidationReport(tuple(issues))
    if deck.slides[0].role != "cover":
        issues.append(Issue("cover_missing", "first slide must be cover", slide_id=deck.slides[0].id))
    legal_slides = [slide for slide in deck.slides if slide.role == "legal"]
    if len(legal_slides) > 1:
        issues.append(Issue("legal_duplicate", "deck may contain at most one legal page"))
    for legal in legal_slides:
        index = deck.slides.index(legal)
        if index != len(deck.slides) - 1:
            issues.append(
                Issue(
                    "legal_not_terminal",
                    "legal page must be the final page",
                    slide_id=legal.id,
                )
            )
        if index == 0 or deck.slides[index - 1].role != "closing":
            issues.append(
                Issue(
                    "legal_previous_role",
                    "legal page must immediately follow closing",
                    slide_id=legal.id,
                )
            )
        if legal.components:
            issues.append(
                Issue(
                    "legal_components",
                    "legal page cannot contain user components",
                    slide_id=legal.id,
                )
            )
    if not legal_slides and deck.slides[-1].role != "closing":
        issues.append(
            Issue("closing_missing", "last slide must be closing", slide_id=deck.slides[-1].id)
        )
    if legal_slides and deck.slides[-1].role != "legal":
        issues.append(
            Issue("legal_not_terminal", "legal page must be the final page")
        )
    for slide in deck.slides:
        if not slide.title.strip():
            issues.append(Issue("title_missing", "slide title is required", slide_id=slide.id))
        if re.search(r"[。，；,;.]$", slide.title.strip()):
            issues.append(
                Issue(
                    "title_terminal_punctuation",
                    "declarative slide title ends with sentence punctuation",
                    "warning",
                    slide.id,
                )
            )
        allowed = brand.allowed_components[slide.role]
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
                    field: metadata.get(field, "")
                    for field in brand.cover_identity_fields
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
    *,
    scenario: Any,
    model: Any = None,
    escalate_codes: set[str] | None = None,
) -> ValidatedDeck:
    scenario_id = str(getattr(scenario, "id", ""))
    if not scenario_id or scenario_id != deck.scenario:
        raise ContractError(
            f"scenario identity mismatch: {scenario_id or '<missing>'} != {deck.scenario}"
        )
    scenario_report = scenario.validate(model, deck)
    if not isinstance(scenario_report, ValidationReport):
        raise ContractError("scenario validate must return ValidationReport")
    report = scenario_report.merge(validate_deck(deck))
    if escalate_codes:
        report = report.escalate(escalate_codes)
    if not report.ok:
        details = ", ".join(issue.code for issue in report.fatal)
        raise ContractError(f"deck validation failed: {details}")
    return ValidatedDeck(deck, report, scenario_id, _VALIDATION_TOKEN)
