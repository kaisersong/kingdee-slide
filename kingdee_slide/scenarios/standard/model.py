from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from kingdee_slide.ir import Component, SourceTrace
from kingdee_slide.validation.issues import ValidationReport


if TYPE_CHECKING:
    from kingdee_slide.fragmentation import FragmentCandidateProjection


@dataclass(frozen=True)
class PresentationContract:
    audience: str
    objective: str
    decision_or_action: str
    duration_minutes: int
    target_slides: int
    long_deck_reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "audience": self.audience,
            "objective": self.objective,
            "decision_or_action": self.decision_or_action,
            "duration_minutes": self.duration_minutes,
            "target_slides": self.target_slides,
            "long_deck_reason": self.long_deck_reason,
        }


@dataclass(frozen=True)
class StandardSlideIntent:
    evidence_refs: tuple[str, ...]
    implication: str
    keep_reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "evidence_refs": list(self.evidence_refs),
            "implication": self.implication,
            "keep_reason": self.keep_reason,
        }


@dataclass(frozen=True)
class SourceRegistryEntry:
    id: str
    kind: str
    file_name: str
    sha256: str
    assurance: str

    def to_dict(self) -> dict[str, str]:
        return {
            "id": self.id,
            "kind": self.kind,
            "file_name": self.file_name,
            "sha256": self.sha256,
            "assurance": self.assurance,
        }


@dataclass(frozen=True)
class StandardTraceMetadata:
    id: str
    explicit_id: bool
    explicit_verified: bool
    field_pointer: str
    source_id: str
    locator: Any


@dataclass(frozen=True)
class StandardSlideSpec:
    title: str
    subtitle: str
    layout: str
    components: tuple[Component, ...]
    notes: str
    source_refs: tuple[str, ...]
    intent: StandardSlideIntent | None = None
    id: str = ""


@dataclass(frozen=True)
class StandardSection:
    title: str
    subtitle: str
    slides: tuple[StandardSlideSpec, ...]
    id: str = ""


@dataclass(frozen=True)
class StandardModel:
    metadata: dict[str, Any]
    sections: tuple[StandardSection, ...]
    closing: dict[str, Any]
    legal: bool
    source_trace: tuple[SourceTrace, ...]
    normalization_report: ValidationReport
    presentation_contract: PresentationContract | None = None
    source_registry: tuple[SourceRegistryEntry, ...] = ()
    trace_metadata: tuple[StandardTraceMetadata, ...] = ()
    strict: bool = False
    identity_version: int | None = None
    deck_id: str = ""
    fragment_projection: FragmentCandidateProjection | None = None
