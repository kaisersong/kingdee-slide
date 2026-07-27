from __future__ import annotations

from collections import Counter

from kingdee_slide.errors import ContractError
from kingdee_slide.fragmentation import FragmentPartitions
from kingdee_slide.ir import KingdeeDeck, validate_structured_identity
from kingdee_slide.validation.issues import Issue, ValidationReport

from .model import MeetingModel
from .plan import plan_meeting


def validate_meeting(
    model: MeetingModel | None,
    deck: KingdeeDeck,
) -> ValidationReport:
    issues: list[Issue] = []
    if model is not None and model.identity_version == 1:
        if type(deck.identity_version) is not int or deck.identity_version != 1:
            issues.append(
                Issue(
                    "meeting_structured_capability",
                    "structured meeting model requires identity_version=1 deck",
                )
            )
        else:
            try:
                if not isinstance(deck.fragment_partitions, FragmentPartitions):
                    raise ContractError(
                        "structured meeting deck requires FragmentPartitions envelope"
                    )
                replayed_envelope = FragmentPartitions.from_ir_dict(
                    deck.fragment_partitions.to_ir_dict()
                )
                if replayed_envelope != deck.fragment_partitions:
                    raise ContractError(
                        "structured meeting fragment envelope replay drift"
                    )
                expected = plan_meeting(model)
                if deck != expected:
                    issues.append(
                        Issue(
                            "meeting_structured_model_deck",
                            "structured meeting deck must exactly match its model plan",
                        )
                    )
            except ContractError as exc:
                issues.append(Issue("meeting_structured_model", str(exc)))
    if deck.identity_version == 1:
        try:
            validate_structured_identity(deck)
        except ContractError as exc:
            issues.append(Issue("meeting_structured_identity", str(exc)))
    if deck.scenario != "meeting-report":
        issues.append(
            Issue(
                "meeting_scenario_identity", "meeting planner produced wrong scenario"
            )
        )
    if deck.slides and deck.slides[0].components:
        issues.append(
            Issue("meeting_cover_components", "meeting cover must have no components")
        )
    closing = next(
        (slide for slide in reversed(deck.slides) if slide.role == "closing"), None
    )
    if closing is not None and closing.components:
        issues.append(
            Issue(
                "meeting_closing_components", "meeting closing must have no components"
            )
        )
    if any(slide.role == "section" for slide in deck.slides):
        issues.append(
            Issue(
                "meeting_section_forbidden",
                "meeting report does not create section pages",
            )
        )

    if model is not None:
        expected_agenda = 1 if len(model.topics) >= 2 else 0
        actual_agenda = sum(slide.role == "agenda" for slide in deck.slides)
        if actual_agenda != expected_agenda:
            issues.append(
                Issue("meeting_agenda_policy", "agenda does not match topic count")
            )
        primary_ids = (
            {topic.id for topic in model.topics}
            if model.identity_version == 1
            else {
                f"slide-topic-{index:02d}" for index in range(1, len(model.topics) + 1)
            }
        )
        actual_ids = {slide.id for slide in deck.slides}
        if not primary_ids.issubset(actual_ids):
            issues.append(
                Issue(
                    "meeting_primary_topic_missing",
                    "every topic must retain one primary content slide",
                )
            )
        if model.identity_version == 1:
            allowed_detail_ids = {
                request.id for request in model.requested_detail_pages
            }
        else:
            detail_ordinals: Counter[str] = Counter()
            allowed_detail_ids = set()
            for request in model.requested_detail_pages:
                detail_ordinals[request.kind] += 1
                allowed_detail_ids.add(
                    f"slide-detail-{request.kind}-{detail_ordinals[request.kind]:02d}"
                )
        if model.identity_version == 1:
            fragment_slide_ids = {
                fragment.slide_id
                for record in (
                    deck.fragment_partitions.families
                    if deck.fragment_partitions
                    else ()
                )
                for fragment in record.fragments
            }
            actual_detail_ids = {
                slide.id
                for slide in deck.slides
                if slide.role == "content" and slide.id not in fragment_slide_ids
            }
        else:
            actual_detail_ids = {
                slide.id
                for slide in deck.slides
                if slide.id.startswith("slide-detail-")
            }
        if actual_detail_ids != allowed_detail_ids:
            issues.append(
                Issue(
                    "meeting_unproven_detail_page",
                    "detail pages must exactly match source-backed user requests",
                )
            )
        return model.normalization_report.merge(ValidationReport(tuple(issues)))
    return ValidationReport(tuple(issues))
