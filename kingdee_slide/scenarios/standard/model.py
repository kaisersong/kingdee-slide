from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from kingdee_slide.ir import Component, SourceTrace


@dataclass(frozen=True)
class StandardSlideSpec:
    title: str
    subtitle: str
    layout: str
    components: tuple[Component, ...]
    notes: str
    source_refs: tuple[str, ...]


@dataclass(frozen=True)
class StandardSection:
    title: str
    subtitle: str
    slides: tuple[StandardSlideSpec, ...]


@dataclass(frozen=True)
class StandardModel:
    metadata: dict[str, Any]
    sections: tuple[StandardSection, ...]
    closing: dict[str, Any]
    source_trace: tuple[SourceTrace, ...]
