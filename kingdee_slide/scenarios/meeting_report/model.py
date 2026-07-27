from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from kingdee_slide.ir import SourceTrace
from kingdee_slide.validation.issues import ValidationReport


if TYPE_CHECKING:
    from kingdee_slide.fragmentation import FragmentCandidateProjection


@dataclass(frozen=True)
class MeetingInfo:
    title: str
    subtitle: str
    group: str
    edition: str
    date_location: str
    speaker: str
    department: str

    def to_dict(self) -> dict[str, str]:
        return {
            "title": self.title,
            "subtitle": self.subtitle,
            "group": self.group,
            "edition": self.edition,
            "date_location": self.date_location,
            "speaker": self.speaker,
            "department": self.department,
        }


@dataclass(frozen=True)
class MeetingReport:
    purpose: str
    audience: str
    tone: str
    desired_action: str
    summary: str

    def to_dict(self) -> dict[str, str]:
        return {
            "purpose": self.purpose,
            "audience": self.audience,
            "tone": self.tone,
            "desired_action": self.desired_action,
            "summary": self.summary,
        }


@dataclass(frozen=True)
class MeetingListItem:
    id: str
    text: str


@dataclass(frozen=True)
class MeetingTopic:
    title: str
    question: str
    stance: str
    recommendations: tuple[str, ...]
    actions: tuple[str, ...]
    metrics: tuple[str, ...]
    risks: tuple[str, ...]
    owners: tuple[str, ...]
    decisions: tuple[str, ...]
    id: str = ""
    recommendation_items: tuple[MeetingListItem, ...] = ()
    action_items: tuple[MeetingListItem, ...] = ()
    metric_items: tuple[MeetingListItem, ...] = ()
    risk_items: tuple[MeetingListItem, ...] = ()
    owner_items: tuple[MeetingListItem, ...] = ()
    decision_items: tuple[MeetingListItem, ...] = ()


@dataclass(frozen=True)
class MeetingClosing:
    summary: str
    next_steps: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {"summary": self.summary, "next_steps": list(self.next_steps)}


@dataclass(frozen=True)
class DetailPageRequest:
    kind: str
    topic_index: int
    source_ref: str
    id: str = ""
    topic_ref: str = ""


@dataclass(frozen=True)
class MeetingModel:
    meeting: MeetingInfo
    report: MeetingReport
    topics: tuple[MeetingTopic, ...]
    closing: MeetingClosing
    source_trace: tuple[SourceTrace, ...]
    requested_detail_pages: tuple[DetailPageRequest, ...]
    metadata: dict[str, Any]
    normalization_report: ValidationReport
    identity_version: int | None = None
    deck_id: str = ""
    fragment_projection: FragmentCandidateProjection | None = None
    source_visibility_inputs: tuple[tuple[str, str], ...] = ()
    visible_source_paths: tuple[str, ...] = ()
    source_visibility_digest: str = ""
    strict_trace: bool = False
    source_trace_digest: str = ""
