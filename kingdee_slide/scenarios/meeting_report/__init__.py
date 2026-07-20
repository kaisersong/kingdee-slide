from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from kingdee_slide.ir import KingdeeDeck
from kingdee_slide.validation.issues import ValidationReport

from .model import MeetingModel
from .normalize import normalize_meeting
from .plan import plan_meeting
from .policy import validate_meeting


@dataclass(frozen=True)
class MeetingReportScenario:
    id: str = "meeting-report"
    policy_version: str = "1"
    supported_roles: frozenset[str] = frozenset(
        {"cover", "agenda", "content", "closing", "legal"}
    )

    def normalize(
        self,
        raw: Mapping[str, Any],
        source_context: Mapping[str, Any] | None = None,
        *,
        strict_trace: bool = False,
    ) -> MeetingModel:
        return normalize_meeting(raw, source_context, strict_trace=strict_trace)

    def plan(self, model: MeetingModel) -> KingdeeDeck:
        return plan_meeting(model)

    def validate(
        self,
        model: MeetingModel | None,
        deck: KingdeeDeck,
    ) -> ValidationReport:
        return validate_meeting(model, deck)


MEETING_REPORT_SCENARIO = MeetingReportScenario()


def build_deck(
    raw: Mapping[str, Any],
    *,
    strict_trace: bool = False,
) -> KingdeeDeck:
    model = MEETING_REPORT_SCENARIO.normalize(raw, strict_trace=strict_trace)
    return MEETING_REPORT_SCENARIO.plan(model)


__all__ = [
    "MEETING_REPORT_SCENARIO",
    "MeetingReportScenario",
    "build_deck",
    "normalize_meeting",
    "plan_meeting",
]
