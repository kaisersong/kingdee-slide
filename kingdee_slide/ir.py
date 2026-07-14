from __future__ import annotations

import copy
import json
from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

from .errors import ContractError


PAGE_ROLES = frozenset({"cover", "agenda", "section", "content", "closing"})
COMPONENT_FIELDS: dict[str, frozenset[str]] = {
    "statement": frozenset({"text", "emphasis"}),
    "bullet-list": frozenset({"items"}),
    "info-cards": frozenset({"items"}),
    "metrics": frozenset({"items"}),
    "comparison": frozenset({"items", "left", "right"}),
    "process": frozenset({"steps"}),
    "timeline": frozenset({"items"}),
    "matrix": frozenset({"items", "rows", "columns"}),
    "quote": frozenset({"text", "attribution"}),
    "image": frozenset({"asset", "src", "alt", "caption"}),
    "simple-table": frozenset({"columns", "rows"}),
}
FORBIDDEN_NESTED_FIELDS = frozenset(
    {
        "html",
        "content_html",
        "raw",
        "markup",
        "template",
        "script",
        "svg",
        "style",
        "css",
        "class",
        "classname",
        "attrs",
    }
)
TRACE_TRANSFORMS = frozenset({"copy", "dedupe", "merge", "summarize"})


def _as_tuple(value: Sequence[Any] | None) -> tuple[Any, ...]:
    return tuple(value or ())


def _reject_nested_injection(value: Any, *, root: bool = False) -> None:
    if isinstance(value, Mapping):
        for key, nested in value.items():
            normalized = str(key).lower()
            if not root and (
                normalized in FORBIDDEN_NESTED_FIELDS or normalized.startswith("on")
            ):
                raise ContractError(f"forbidden nested field: {key}")
            _reject_nested_injection(nested)
    elif isinstance(value, (list, tuple)):
        for nested in value:
            _reject_nested_injection(nested)


@dataclass(frozen=True)
class SourceTrace:
    id: str
    field_path: str
    source_excerpt: str
    transform: str = "copy"
    legacy_transform: str | None = None
    verified: bool = True
    qualifiers: tuple[str, ...] = ()
    missing: bool = False

    def __post_init__(self) -> None:
        if not self.id.strip():
            raise ContractError("source trace id is required")
        if self.transform not in TRACE_TRANSFORMS:
            raise ContractError(f"unknown source transform: {self.transform}")
        object.__setattr__(self, "qualifiers", tuple(self.qualifiers))

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "field_path": self.field_path,
            "source_excerpt": self.source_excerpt,
            "transform": self.transform,
            "legacy_transform": self.legacy_transform,
            "verified": self.verified,
            "qualifiers": list(self.qualifiers),
            "missing": self.missing,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "SourceTrace":
        return cls(
            id=str(data["id"]),
            field_path=str(data.get("field_path", "")),
            source_excerpt=str(data.get("source_excerpt", "")),
            transform=str(data.get("transform", "copy")),
            legacy_transform=data.get("legacy_transform"),
            verified=bool(data.get("verified", True)),
            qualifiers=tuple(str(item) for item in data.get("qualifiers", ())),
            missing=bool(data.get("missing", False)),
        )


@dataclass(frozen=True)
class Component:
    kind: str
    data: dict[str, Any] = field(default_factory=dict)
    source_refs: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.kind not in COMPONENT_FIELDS:
            raise ContractError(f"unknown component kind: {self.kind}")
        payload = copy.deepcopy(dict(self.data))
        unknown = set(payload) - COMPONENT_FIELDS[self.kind]
        if unknown:
            raise ContractError(f"unknown field for {self.kind}: {sorted(unknown)[0]}")
        _reject_nested_injection(payload, root=True)
        if self.kind == "image" and "src" in payload:
            src = str(payload["src"]).strip().lower()
            if not src.startswith("data:image/"):
                raise ContractError(f"unsafe image source: {payload['src']}")
        try:
            json.dumps(payload, ensure_ascii=False)
        except (TypeError, ValueError) as exc:
            raise ContractError("component data must be JSON serializable") from exc
        object.__setattr__(self, "data", payload)
        object.__setattr__(self, "source_refs", tuple(self.source_refs))

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "data": copy.deepcopy(self.data),
            "source_refs": list(self.source_refs),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "Component":
        return cls(
            kind=str(data["kind"]),
            data=dict(data.get("data", {})),
            source_refs=tuple(str(item) for item in data.get("source_refs", ())),
        )


@dataclass(frozen=True)
class Slide:
    id: str
    role: str
    title: str
    subtitle: str = ""
    layout: str = ""
    components: tuple[Component, ...] = ()
    notes: str = ""
    source_refs: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.role not in PAGE_ROLES:
            raise ContractError(f"unknown page role: {self.role}")
        if not self.id.strip():
            raise ContractError("slide id is required")
        object.__setattr__(self, "components", tuple(self.components))
        object.__setattr__(self, "source_refs", tuple(self.source_refs))

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "role": self.role,
            "title": self.title,
            "subtitle": self.subtitle,
            "layout": self.layout,
            "components": [component.to_dict() for component in self.components],
            "notes": self.notes,
            "source_refs": list(self.source_refs),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "Slide":
        return cls(
            id=str(data["id"]),
            role=str(data["role"]),
            title=str(data.get("title", "")),
            subtitle=str(data.get("subtitle", "")),
            layout=str(data.get("layout", "")),
            components=tuple(
                Component.from_dict(component) for component in data.get("components", ())
            ),
            notes=str(data.get("notes", "")),
            source_refs=tuple(str(item) for item in data.get("source_refs", ())),
        )


@dataclass(frozen=True)
class KingdeeDeck:
    deck_id: str
    scenario: str
    metadata: dict[str, Any]
    slides: tuple[Slide, ...]
    source_trace: tuple[SourceTrace, ...] = ()
    schema_version: str = "1.0"

    def __post_init__(self) -> None:
        slides = tuple(self.slides)
        traces = tuple(self.source_trace)
        slide_ids = [slide.id for slide in slides]
        if len(slide_ids) != len(set(slide_ids)):
            raise ContractError("duplicate slide id")
        trace_ids = [trace.id for trace in traces]
        if len(trace_ids) != len(set(trace_ids)):
            raise ContractError("duplicate source trace id")
        known_refs = set(trace_ids)
        referenced = {
            ref
            for slide in slides
            for ref in (*slide.source_refs, *(r for c in slide.components for r in c.source_refs))
        }
        unknown_refs = referenced - known_refs
        if unknown_refs:
            raise ContractError(f"unknown source ref: {sorted(unknown_refs)[0]}")
        metadata = copy.deepcopy(dict(self.metadata))
        try:
            json.dumps(metadata, ensure_ascii=False)
        except (TypeError, ValueError) as exc:
            raise ContractError("deck metadata must be JSON serializable") from exc
        object.__setattr__(self, "metadata", metadata)
        object.__setattr__(self, "slides", slides)
        object.__setattr__(self, "source_trace", traces)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "deck_id": self.deck_id,
            "scenario": self.scenario,
            "metadata": copy.deepcopy(self.metadata),
            "slides": [slide.to_dict() for slide in self.slides],
            "source_trace": [trace.to_dict() for trace in self.source_trace],
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "KingdeeDeck":
        return cls(
            schema_version=str(data.get("schema_version", "1.0")),
            deck_id=str(data["deck_id"]),
            scenario=str(data["scenario"]),
            metadata=dict(data.get("metadata", {})),
            slides=tuple(Slide.from_dict(slide) for slide in data.get("slides", ())),
            source_trace=tuple(
                SourceTrace.from_dict(trace) for trace in data.get("source_trace", ())
            ),
        )
