from __future__ import annotations

import copy
import json
import math
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Iterable, Mapping, Sequence

from .errors import ContractError


if TYPE_CHECKING:
    from .fragmentation import FragmentPartitions


PAGE_ROLES = frozenset({"cover", "agenda", "section", "content", "closing", "legal"})
COMPONENT_FIELDS: dict[str, frozenset[str]] = {
    "statement": frozenset({"text", "emphasis"}),
    "bullet-list": frozenset({"items"}),
    "info-cards": frozenset({"items"}),
    "metrics": frozenset({"items"}),
    "bar-chart": frozenset({"items", "unit"}),
    "donut-chart": frozenset({"items", "unit", "total_label"}),
    "comparison": frozenset({"items", "left", "right"}),
    "process": frozenset({"steps"}),
    "timeline": frozenset({"items"}),
    "matrix": frozenset({"items", "rows", "columns"}),
    "quote": frozenset({"text", "attribution"}),
    "image": frozenset({"asset", "src", "alt", "caption"}),
    "video": frozenset({"src", "poster", "captions", "alt", "caption"}),
    "simple-table": frozenset({"columns", "rows"}),
    "icon-grid": frozenset({"items"}),
    "icon-feature-list": frozenset({"items"}),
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
STABLE_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
COMPONENT_COLLECTION_FIELDS: dict[str, tuple[str, ...]] = {
    "bullet-list": ("items",),
    "info-cards": ("items",),
    "metrics": ("items",),
    "bar-chart": ("items",),
    "donut-chart": ("items",),
    "comparison": ("items",),
    "process": ("steps",),
    "timeline": ("items",),
    "matrix": ("items",),
    "icon-grid": ("items",),
    "icon-feature-list": ("items",),
}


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


def _require_text(value: Any, path: str, *, allow_empty: bool = False) -> None:
    if not isinstance(value, str) or (not allow_empty and not value.strip()):
        raise ContractError(f"{path} must be a non-empty string")


def _validate_stable_id(value: Any, path: str) -> None:
    if not isinstance(value, str) or not value:
        raise ContractError(f"missing identity: {path}")
    if not STABLE_ID_PATTERN.fullmatch(value):
        raise ContractError(f"invalid identity: {path}")


def _first_mapping_key(keys: Iterable[Any]) -> str:
    return min(str(key) for key in keys)


def _validate_object(
    value: Any,
    path: str,
    *,
    allowed: frozenset[str],
    required: frozenset[str] = frozenset(),
) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ContractError(f"{path} must be an object")
    unknown = set(value) - allowed
    if unknown:
        raise ContractError(
            f"unknown nested field for {path}: {_first_mapping_key(unknown)}"
        )
    missing = required - set(value)
    if missing:
        raise ContractError(f"missing nested field for {path}: {sorted(missing)[0]}")
    return value


def parse_identity_capability(
    data: Mapping[str, Any],
    *,
    path: str = "$",
) -> int | None:
    if not isinstance(data, Mapping):
        raise ContractError(f"{path} must be an object")
    if "identity" not in data:
        return None
    identity_path = f"{path}.identity"
    identity = data["identity"]
    if not isinstance(identity, Mapping):
        raise ContractError(f"{identity_path} must be an object")
    if set(identity) != {"version"}:
        missing = {"version"} - set(identity)
        if missing:
            raise ContractError(f"{identity_path} missing field: version")
        unknown = set(identity) - {"version"}
        raise ContractError(
            f"{identity_path} unknown field: {_first_mapping_key(unknown)}"
        )
    version = identity["version"]
    if isinstance(version, bool) or not isinstance(version, int) or version != 1:
        raise ContractError(f"{identity_path}.version must be the literal integer 1")
    return 1


def _validate_text_item(
    value: Any,
    path: str,
    *,
    required_title: bool = False,
    required_value: bool = False,
) -> None:
    if required_value:
        item = _validate_object(
            value,
            path,
            allowed=frozenset({"id", "label", "value"}),
            required=frozenset({"label", "value"}),
        )
        _require_text(item["label"], f"{path}.label")
        _require_text(item["value"], f"{path}.value")
        return
    item = _validate_object(
        value,
        path,
        allowed=frozenset({"id", "title", "text", "description"}),
        required=frozenset({"title"}) if required_title else frozenset(),
    )
    if required_title:
        _require_text(item["title"], f"{path}.title")
    text_keys = [key for key in ("text", "description") if key in item]
    if not text_keys and not (not required_title and "title" in item):
        raise ContractError(f"{path} requires text or description")
    for key in text_keys:
        _require_text(item[key], f"{path}.{key}")
    if "title" in item:
        _require_text(item["title"], f"{path}.title")


def _validate_item_array(
    value: Any,
    path: str,
    *,
    required_title: bool = False,
    required_value: bool = False,
) -> None:
    if not isinstance(value, list) or not value:
        raise ContractError(f"{path} must be a non-empty array")
    for index, item in enumerate(value):
        _validate_text_item(
            item,
            f"{path}[{index}]",
            required_title=required_title,
            required_value=required_value,
        )


def _validate_component_payload(kind: str, payload: Mapping[str, Any]) -> None:
    if kind == "statement":
        _require_text(payload.get("text"), "statement.text")
        emphasis = payload.get("emphasis")
        if emphasis is not None and not isinstance(emphasis, (str, bool)):
            if isinstance(emphasis, Mapping) and emphasis:
                raise ContractError(
                    "unknown nested field for statement.emphasis: "
                    f"{_first_mapping_key(emphasis)}"
                )
            raise ContractError("statement.emphasis must be text or boolean")
        return
    if kind == "bullet-list":
        _validate_item_array(payload.get("items"), "bullet-list.items")
        return
    if kind in {"info-cards", "comparison", "matrix"}:
        if kind == "comparison" and "items" not in payload:
            for side in ("left", "right"):
                _validate_text_item(payload.get(side), f"comparison.{side}", required_title=True)
            return
        _validate_item_array(payload.get("items"), f"{kind}.items", required_title=True)
        return
    if kind == "metrics":
        _validate_item_array(payload.get("items"), "metrics.items", required_value=True)
        return
    if kind in {"bar-chart", "donut-chart"}:
        items = payload.get("items")
        maximum_items = 8 if kind == "bar-chart" else 6
        if not isinstance(items, list) or not 2 <= len(items) <= maximum_items:
            raise ContractError(
                f"{kind}.items must contain between 2 and {maximum_items} items"
            )
        if "unit" in payload:
            _require_text(payload["unit"], f"{kind}.unit", allow_empty=True)
        if "total_label" in payload:
            _require_text(
                payload["total_label"], f"{kind}.total_label", allow_empty=True
            )
        for index, raw_item in enumerate(items):
            path = f"{kind}.items[{index}]"
            item = _validate_object(
                raw_item,
                path,
                allowed=frozenset({"id", "label", "value", "display"}),
                required=frozenset({"label", "value"}),
            )
            _require_text(item["label"], f"{path}.label")
            value = item["value"]
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(float(value))
                or value < 0
            ):
                raise ContractError(f"{path}.value must be a finite non-negative number")
            if "display" in item:
                _require_text(item["display"], f"{path}.display")
        return
    if kind in {"process", "timeline"}:
        key = "steps" if kind == "process" else "items"
        _validate_item_array(payload.get(key), f"{kind}.{key}", required_title=True)
        return
    if kind == "quote":
        _require_text(payload.get("text"), "quote.text")
        if "attribution" in payload:
            _require_text(payload["attribution"], "quote.attribution", allow_empty=True)
        return
    if kind == "image":
        has_asset = bool(str(payload.get("asset", "")).strip())
        has_src = bool(str(payload.get("src", "")).strip())
        if has_asset == has_src:
            raise ContractError("image requires exactly one of asset or src")
        for key in ("asset", "src", "alt", "caption"):
            if key in payload:
                _require_text(payload[key], f"image.{key}", allow_empty=key in {"alt", "caption"})
        return
    if kind == "video":
        _require_text(payload.get("src"), "video.src")
        for key in ("poster", "captions", "alt", "caption"):
            if key in payload:
                _require_text(payload[key], f"video.{key}", allow_empty=key in {"alt", "caption"})
        return
    if kind == "simple-table":
        columns = payload.get("columns")
        rows = payload.get("rows")
        if not isinstance(columns, list) or not columns:
            raise ContractError("simple-table.columns must be a non-empty array")
        for index, column in enumerate(columns):
            _require_text(column, f"simple-table.columns[{index}]")
        if not isinstance(rows, list) or not rows:
            raise ContractError("simple-table.rows must be a non-empty array")
        for row_index, row in enumerate(rows):
            if not isinstance(row, list) or len(row) != len(columns):
                raise ContractError(
                    f"simple-table.rows[{row_index}] must match the column count"
                )
            for cell_index, cell in enumerate(row):
                _require_text(
                    cell,
                    f"simple-table.rows[{row_index}][{cell_index}]",
                    allow_empty=True,
                )
        return
    if kind in {"icon-grid", "icon-feature-list"}:
        items = payload.get("items")
        if not isinstance(items, list) or not items:
            raise ContractError(f"{kind}.items must be a non-empty array")
        for index, raw_item in enumerate(items):
            path = f"{kind} item {index + 1}"
            allowed = (
                frozenset({"id", "icon", "title"})
                if kind == "icon-grid"
                else frozenset({"id", "icon", "title", "text"})
            )
            required = allowed - {"id"}
            item = _validate_object(raw_item, path, allowed=allowed, required=required)
            for key in required:
                _require_text(item[key], f"{path}.{key}")
            if kind == "icon-grid" and len(str(item["title"]).strip()) > 16:
                raise ContractError(f"{path} requires a short title of at most 16 characters")
            try:
                from kingdee_slide.brand.icons import icon_exists
            except ModuleNotFoundError as exc:
                raise ContractError("group icon catalog is unavailable") from exc
            if not icon_exists(str(item["icon"])):
                raise ContractError(f"unknown icon: {item['icon']}")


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
        if self.legacy_transform is not None and not isinstance(
            self.legacy_transform, str
        ):
            raise ContractError("legacy_transform must be a string or null")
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
        verified = data.get("verified", True)
        missing = data.get("missing", False)
        if not isinstance(verified, bool):
            raise ContractError("verified must be a boolean")
        if not isinstance(missing, bool):
            raise ContractError("missing must be a boolean")
        return cls(
            id=str(data["id"]),
            field_path=str(data.get("field_path", "")),
            source_excerpt=str(data.get("source_excerpt", "")),
            transform=str(data.get("transform", "copy")),
            legacy_transform=data.get("legacy_transform"),
            verified=verified,
            qualifiers=tuple(str(item) for item in data.get("qualifiers", ())),
            missing=missing,
        )


@dataclass(frozen=True)
class Component:
    kind: str
    data: dict[str, Any] = field(default_factory=dict)
    source_refs: tuple[str, ...] = ()
    id: str = ""

    def __post_init__(self) -> None:
        if self.kind not in COMPONENT_FIELDS:
            raise ContractError(f"unknown component kind: {self.kind}")
        payload = copy.deepcopy(dict(self.data))
        unknown = set(payload) - COMPONENT_FIELDS[self.kind]
        if unknown:
            raise ContractError(
                f"unknown field for {self.kind}: {_first_mapping_key(unknown)}"
            )
        _reject_nested_injection(payload, root=True)
        _validate_component_payload(self.kind, payload)
        if self.kind in {"bar-chart", "donut-chart"} and not self.source_refs:
            raise ContractError(f"{self.kind} requires source refs")
        if self.kind == "image" and "src" in payload:
            from kingdee_slide.media import (
                is_canonical_media_reference,
                is_safe_image_data_url,
            )

            src = str(payload["src"]).strip()
            if not (
                is_safe_image_data_url(src)
                or is_canonical_media_reference(src, role="image")
            ):
                raise ContractError(f"unsafe image source: {payload['src']}")
        if self.kind == "video":
            from kingdee_slide.media import (
                is_canonical_media_reference,
                is_safe_caption_data_url,
                is_safe_image_data_url,
            )

            if not is_canonical_media_reference(str(payload["src"]), role="video"):
                raise ContractError(f"unsafe video source: {payload['src']}")
            poster = str(payload.get("poster", ""))
            if poster and not (
                is_safe_image_data_url(poster)
                or is_canonical_media_reference(poster, role="poster")
            ):
                raise ContractError(f"unsafe video poster: {poster}")
            captions = str(payload.get("captions", ""))
            if captions and not is_safe_caption_data_url(captions):
                raise ContractError(f"unsafe video captions: {captions}")
        try:
            json.dumps(payload, ensure_ascii=False)
        except (TypeError, ValueError) as exc:
            raise ContractError("component data must be JSON serializable") from exc
        object.__setattr__(self, "data", payload)
        object.__setattr__(self, "source_refs", tuple(self.source_refs))

    def to_dict(self) -> dict[str, Any]:
        payload = {
            "kind": self.kind,
            "data": copy.deepcopy(self.data),
            "source_refs": list(self.source_refs),
        }
        if self.id:
            payload["id"] = self.id
        return payload

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "Component":
        return cls(
            kind=str(data["kind"]),
            data=dict(data.get("data", {})),
            source_refs=tuple(str(item) for item in data.get("source_refs", ())),
            id=str(data.get("id", "")),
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
    semantic_key: str = ""

    def __post_init__(self) -> None:
        if self.role not in PAGE_ROLES:
            raise ContractError(f"unknown page role: {self.role}")
        if not self.id.strip():
            raise ContractError("slide id is required")
        object.__setattr__(self, "components", tuple(self.components))
        object.__setattr__(self, "source_refs", tuple(self.source_refs))

    def to_dict(self) -> dict[str, Any]:
        payload = {
            "id": self.id,
            "role": self.role,
            "title": self.title,
            "subtitle": self.subtitle,
            "layout": self.layout,
            "components": [component.to_dict() for component in self.components],
            "notes": self.notes,
            "source_refs": list(self.source_refs),
        }
        if self.semantic_key:
            payload["semantic_key"] = self.semantic_key
        return payload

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
            semantic_key=str(data.get("semantic_key", "")),
        )


def validate_structured_identity(deck: "KingdeeDeck") -> None:
    if deck.identity_version is not None or deck.fragment_partitions is not None:
        if (
            isinstance(deck.identity_version, bool)
            or not isinstance(deck.identity_version, int)
            or deck.identity_version != 1
        ):
            raise ContractError(
                "identity_version must be the literal integer 1"
            )
        from .fragmentation import FragmentPartitions

        if not isinstance(deck.fragment_partitions, FragmentPartitions):
            raise ContractError(
                "identity_version=1 requires a FragmentPartitions envelope"
            )
        from .canonical_json import canonical_json_bytes

        try:
            deck.fragment_partitions.__post_init__()
            payload = deck.to_dict()
            replayed_payload = KingdeeDeck.from_dict(payload).to_dict()
            if canonical_json_bytes(payload) != canonical_json_bytes(
                replayed_payload
            ):
                raise ContractError(
                    "structured deck exact-type replay drift"
                )
        except ContractError:
            raise
        except (AttributeError, KeyError, TypeError, ValueError) as exc:
            raise ContractError(
                f"structured deck exact-type replay failed: {exc}"
            ) from exc

    identities: dict[str, str] = {}

    def require_unique(value: Any, path: str) -> None:
        _validate_stable_id(value, path)
        if value in identities:
            raise ContractError(
                f"duplicate identity: {value}; {path} conflicts with {identities[value]}"
            )
        identities[value] = path

    for slide_index, slide in enumerate(deck.slides):
        require_unique(slide.id, f"slides[{slide_index}].id")
        require_unique(slide.semantic_key, f"slides[{slide_index}].semantic_key")
        for component_index, component in enumerate(slide.components):
            component_path = f"slides[{slide_index}].components[{component_index}]"
            require_unique(component.id, f"{component_path}.id")
            if not isinstance(component.data, Mapping):
                raise ContractError(
                    f"invalid structured component identity: "
                    f"{component_path}.data must be an object"
                )
            if component.kind == "simple-table":
                raise ContractError(
                    "unsupported structured identity: "
                    f"{component_path}.data (simple-table rows and columns lack item IDs)"
                )
            for field_name in COMPONENT_COLLECTION_FIELDS.get(component.kind, ()):
                collection_path = f"{component_path}.data.{field_name}"
                if (
                    component.kind == "comparison"
                    and field_name == "items"
                    and field_name not in component.data
                ):
                    for side in ("left", "right"):
                        _validate_text_item(
                            component.data.get(side),
                            f"{component_path}.data.{side}",
                            required_title=True,
                        )
                    continue
                items = component.data.get(field_name)
                if not isinstance(items, list) or not items:
                    raise ContractError(
                        f"invalid structured collection identity: "
                        f"{collection_path} must be a non-empty array"
                    )
                for item_index, item in enumerate(items):
                    item_path = f"{collection_path}[{item_index}]"
                    if not isinstance(item, Mapping):
                        raise ContractError(
                            f"invalid structured collection identity: {item_path} must be an object"
                        )
                    require_unique(
                        item.get("id"),
                        f"{item_path}.id",
                    )
    for trace_index, trace in enumerate(deck.source_trace):
        require_unique(trace.id, f"source_trace[{trace_index}].id")


@dataclass(frozen=True)
class KingdeeDeck:
    deck_id: str
    scenario: str
    metadata: dict[str, Any]
    slides: tuple[Slide, ...]
    source_trace: tuple[SourceTrace, ...] = ()
    schema_version: str = "1.0"
    identity_version: int | None = None
    fragment_partitions: FragmentPartitions | None = None

    def __post_init__(self) -> None:
        if self.identity_version is not None and (
            isinstance(self.identity_version, bool)
            or not isinstance(self.identity_version, int)
            or self.identity_version != 1
        ):
            raise ContractError("identity_version must be None or the literal integer 1")
        if self.identity_version is None:
            if self.fragment_partitions is not None:
                raise ContractError(
                    "legacy identity_version requires fragment_partitions=None"
                )
        else:
            from .fragmentation import FragmentPartitions

            if not isinstance(self.fragment_partitions, FragmentPartitions):
                raise ContractError(
                    "identity_version=1 requires a FragmentPartitions envelope"
                )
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
        payload = {
            "schema_version": self.schema_version,
            "deck_id": self.deck_id,
            "scenario": self.scenario,
            "metadata": copy.deepcopy(self.metadata),
            "slides": [slide.to_dict() for slide in self.slides],
            "source_trace": [trace.to_dict() for trace in self.source_trace],
        }
        if self.identity_version == 1:
            from .fragmentation import FragmentPartitions

            if not isinstance(self.fragment_partitions, FragmentPartitions):
                raise ContractError(
                    "identity_version=1 requires a FragmentPartitions envelope"
                )
            payload["identity_version"] = 1
            payload["fragment_partitions"] = self.fragment_partitions.to_ir_dict()
        return payload

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "KingdeeDeck":
        identity_version = data.get("identity_version")
        fragment_partitions = None
        if "fragment_partitions" in data:
            from .fragmentation import FragmentPartitions

            fragment_partitions = FragmentPartitions.from_ir_dict(
                data["fragment_partitions"]
            )
        return cls(
            schema_version=str(data.get("schema_version", "1.0")),
            deck_id=str(data["deck_id"]),
            scenario=str(data["scenario"]),
            metadata=dict(data.get("metadata", {})),
            slides=tuple(Slide.from_dict(slide) for slide in data.get("slides", ())),
            source_trace=tuple(
                SourceTrace.from_dict(trace) for trace in data.get("source_trace", ())
            ),
            identity_version=identity_version,
            fragment_partitions=fragment_partitions,
        )
