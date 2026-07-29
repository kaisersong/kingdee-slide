from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from kingdee_slide.canonical_json import canonical_json_bytes
from kingdee_slide.errors import ContractError

from .source_map import iter_component_leaf_bindings
from .types import Binding, EditorDoc, EditorPolicy


_BINDING = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
_PHASE1A_REGISTRY = Path(__file__).with_name(
    "phase1a-field-registry-v1.json"
)
_PHASE1A_FIELDS = frozenset(
    {"registryVersion", "rules", "registryDigest"}
)
_PHASE1A_RULE_FIELDS = frozenset(
    {
        "slideRoles",
        "slideFields",
        "coverMetadata",
        "components",
        "notes",
    }
)
_COVER_METADATA_ORDER = {
    "standard": (
        "speaker",
        "department",
        "meeting_group",
        "edition",
        "date_location",
    ),
    "meeting-report": (
        "date_location",
        "year",
        "meeting_group",
        "edition",
        "speaker",
        "department",
    ),
}


def parse_binding(value: str) -> Binding:
    if not isinstance(value, str):
        raise ContractError("binding must be text")
    normalized = unicodedata.normalize(
        "NFC",
        value.replace("\r\n", "\n").replace("\r", "\n"),
    )
    if not _BINDING.fullmatch(normalized):
        raise ContractError(f"invalid binding: {value!r}")
    return {"path": normalized}


def _leaf_value(data: Mapping[str, Any], binding: str, component_binding: str) -> Any:
    suffix = binding[len(component_binding) + 1 :]
    parts = suffix.split(".")
    if parts[0] == "items" and len(parts) == 3:
        item_id, field = parts[1:]
        for item in data.get("items", []):
            if isinstance(item, Mapping) and item.get("id") == item_id:
                return item[field]
        raise ContractError(f"binding does not resolve: {binding}")
    if len(parts) == 1 and parts[0] in data:
        return data[parts[0]]
    raise ContractError(f"binding does not resolve: {binding}")


def _component_binding_order(
    component: Mapping[str, Any],
    leaves: list[tuple[str, str]],
) -> list[tuple[str, str]]:
    if component.get("type") != "metrics":
        return leaves
    items = component.get("data", {}).get("items", [])
    item_order = {
        item.get("id"): index
        for index, item in enumerate(items)
        if isinstance(item, Mapping)
    }
    original_order = {
        binding: index for index, (binding, _path) in enumerate(leaves)
    }

    def metric_key(leaf: tuple[str, str]) -> tuple[int, int, int]:
        parts = leaf[0].rsplit(".", 2)
        item_id = parts[-2] if len(parts) == 3 else ""
        field = parts[-1]
        order = {"value": 0, "label": 1}
        return (
            item_order.get(item_id, len(item_order)),
            order.get(field, 2),
            original_order[leaf[0]],
        )

    return sorted(leaves, key=metric_key)


def bindings_for_doc(doc: EditorDoc) -> tuple[Binding, ...]:
    if not isinstance(doc, Mapping):
        raise ContractError("bindings_for_doc requires an EditorDoc object")
    result: list[Binding] = []
    seen: set[str] = set()

    def add(binding: Binding) -> None:
        path = parse_binding(binding["path"])["path"]
        if path in seen:
            raise ContractError(f"duplicate binding: {path}")
        seen.add(path)
        result.append({**binding, "path": path})

    try:
        for slide_index, slide in enumerate(doc["slides"]):
            cover_prefix: tuple[str, ...] = ()
            cover_suffix: tuple[str, ...] = ()
            if slide["role"] == "cover":
                metadata_order = _COVER_METADATA_ORDER[doc["scenario"]]
                if doc["scenario"] == "meeting-report":
                    cover_prefix = metadata_order[:2]
                    cover_suffix = metadata_order[2:]
                else:
                    cover_suffix = metadata_order

            def add_metadata(fields: tuple[str, ...]) -> None:
                for field in fields:
                    value = doc["metadata"].get(field)
                    if value in {None, ""}:
                        continue
                    add(
                        {
                            "path": f"metadata.{field}",
                            "policyRef": (
                                "cover-title"
                                if field == "year"
                                else "cover-subtitle"
                            ),
                            "value": value,
                        }
                    )

            add_metadata(cover_prefix)
            add(
                {
                    "path": slide["title"]["binding"],
                    "policyRef": slide["title"]["policyRef"],
                    "value": slide["title"]["value"],
                }
            )
            subtitle = slide["subtitle"]
            if subtitle is not None:
                add(
                    {
                        "path": subtitle["binding"],
                        "policyRef": subtitle["policyRef"],
                        "value": subtitle["value"],
                    }
                )
            add_metadata(cover_suffix)
            for component_index, component in enumerate(slide["components"]):
                data = component["data"]
                leaves = list(
                    iter_component_leaf_bindings(
                        data,
                        component_binding=component["binding"],
                        path=(
                            f"$.slides[{slide_index}].components"
                            f"[{component_index}].data"
                        ),
                    )
                )
                for binding, _ in _component_binding_order(
                    component,
                    leaves,
                ):
                    add(
                        {
                            "path": binding,
                            "policyRef": component["policyRef"],
                            "value": _leaf_value(
                                data,
                                binding,
                                component["binding"],
                            ),
                        }
                    )
                if component["type"] in {"bar-chart", "donut-chart"}:
                    _add_computed_chart_display_bindings(
                        add, component, data
                    )
    except ContractError:
        raise
    except (KeyError, TypeError) as exc:
        raise ContractError("invalid EditorDoc binding structure") from exc
    return tuple(result)


def _default_chart_item_display(item: Mapping[str, Any], unit: str) -> str:
    """Mirror kingdee_slide.renderer.components._render_bar_chart's /
    _render_donut_chart's `default_display = f"{value:g}{unit}"` formula
    exactly -- this is the text a browser actually shows for a chart item
    that has no explicit `display` override."""

    return f"{float(item['value']):g}{unit}"


def _add_computed_chart_display_bindings(
    add: Any,
    component: Mapping[str, Any],
    data: Mapping[str, Any],
) -> None:
    """bar-chart/donut-chart items always show *some* display text for
    their value (either an explicit `display` override or a computed
    default), but iter_component_leaf_bindings only registers a binding
    for fields actually present in the data. Without this, an item with
    no explicit `display` has no binding at all attached to its visible
    value text -- editing it would silently do nothing, and the DOM
    binding-claim (which matches by exact visible text, not field name)
    would leave that node unclaimed. Materializing a `.display` binding
    here, always present and always equal to the text actually shown,
    keeps the raw numeric `value` field itself untouched by edits (it
    keeps driving bar-ratio/conic-gradient geometry) while giving every
    chart item's caption a genuine, hash-consistent, patchable binding."""

    unit = str(data.get("unit", ""))
    for item in data.get("items", []):
        if not isinstance(item, Mapping) or "display" in item:
            continue
        add(
            {
                "path": f"{component['binding']}.items.{item['id']}.display",
                "policyRef": component["policyRef"],
                "value": _default_chart_item_display(item, unit),
            }
        )


def _reject_duplicate_object_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    seen: set[str] = set()
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in seen:
            raise ContractError(
                f"Phase 1A field registry has duplicate key: {key}"
            )
        seen.add(key)
        result[key] = value
    return result


def _load_phase1a_registry() -> dict[str, Any]:
    try:
        registry = json.loads(
            _PHASE1A_REGISTRY.read_text(encoding="utf-8"),
            object_pairs_hook=_reject_duplicate_object_keys,
        )
    except ContractError:
        raise
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ContractError("cannot load Phase 1A field registry") from exc
    if not isinstance(registry, dict) or set(registry) != _PHASE1A_FIELDS:
        raise ContractError("Phase 1A field registry must be closed")
    rules = registry["rules"]
    if not isinstance(rules, dict) or set(rules) != _PHASE1A_RULE_FIELDS:
        raise ContractError("Phase 1A rules must be closed")
    expected_rules = {
        "slideRoles": {
            "standard": ["cover", "section", "content"],
            "meeting-report": [
                "cover",
                "section",
                "content",
                "closing",
            ],
        },
        "slideFields": ["title", "subtitle"],
        "coverMetadata": [
            "speaker",
            "department",
            "meeting_group",
            "edition",
            "date_location",
            "year",
        ],
        "components": {
            "statement": {"fields": ["text"]},
            "bullet-list": {"itemFields": ["text"]},
            "info-cards": {
                "itemFields": ["title"],
                "bodyPrecedence": ["text", "description"],
            },
            "metrics": {"itemFields": ["value", "label"]},
            "bar-chart": {"itemFields": ["label", "display"]},
            "donut-chart": {"itemFields": ["label", "display"]},
        },
        "notes": "locked",
    }
    if registry["registryVersion"] != 1 or rules != expected_rules:
        raise ContractError("Phase 1A registry rules are not canonical")
    core = {
        "registryVersion": registry["registryVersion"],
        "rules": rules,
    }
    digest = "sha256:" + hashlib.sha256(
        canonical_json_bytes(core)
    ).hexdigest()
    if registry["registryDigest"] != digest:
        raise ContractError("Phase 1A field registry digest mismatch")
    return registry


def phase1a_bindings_for_doc(
    doc: EditorDoc,
    policy: EditorPolicy,
) -> tuple[str, ...]:
    from .policy import resolve_editor_policy

    expected_policy = resolve_editor_policy(doc)
    if canonical_json_bytes(policy) != canonical_json_bytes(expected_policy):
        raise ContractError("Phase 1A policy authority mismatch")
    registry = _load_phase1a_registry()
    rules = registry["rules"]
    allowed_roles = set(rules["slideRoles"][doc["scenario"]])
    result: list[str] = []

    for slide in doc["slides"]:
        if slide["role"] in allowed_roles:
            for field in rules["slideFields"]:
                bound = slide[field]
                if bound is not None:
                    result.append(bound["binding"])
        if slide["role"] == "cover":
            for field in _COVER_METADATA_ORDER[doc["scenario"]]:
                if (
                    field in rules["coverMetadata"]
                    and doc["metadata"].get(field) not in {None, ""}
                ):
                    result.append(f"metadata.{field}")
        for component in slide["components"]:
            data = component["data"]
            if component["type"] == "statement":
                for field in rules["components"]["statement"]["fields"]:
                    if field in data:
                        result.append(
                            f"{component['binding']}.{field}"
                        )
            elif component["type"] == "bullet-list":
                for item in data.get("items", []):
                    if not isinstance(item, Mapping):
                        continue
                    for field in rules["components"]["bullet-list"][
                        "itemFields"
                    ]:
                        if field in item:
                            result.append(
                                f"{component['binding']}.items."
                                f"{item['id']}.{field}"
                            )
            elif component["type"] == "info-cards":
                for item in data.get("items", []):
                    if not isinstance(item, Mapping):
                        continue
                    for field in rules["components"]["info-cards"][
                        "itemFields"
                    ]:
                        if field in item:
                            result.append(
                                f"{component['binding']}.items."
                                f"{item['id']}.{field}"
                            )
                    body = next(
                        (
                            field
                            for field in rules["components"]["info-cards"][
                                "bodyPrecedence"
                            ]
                            if field in item
                        ),
                        None,
                    )
                    if body is not None:
                        result.append(
                            f"{component['binding']}.items.{item['id']}.{body}"
                        )
            elif component["type"] == "metrics":
                for item in data.get("items", []):
                    if not isinstance(item, Mapping):
                        continue
                    for field in rules["components"]["metrics"][
                        "itemFields"
                    ]:
                        if field in item:
                            result.append(
                                f"{component['binding']}.items."
                                f"{item['id']}.{field}"
                            )
            elif component["type"] in {"bar-chart", "donut-chart"}:
                for item in data.get("items", []):
                    if not isinstance(item, Mapping):
                        continue
                    for field in rules["components"][component["type"]][
                        "itemFields"
                    ]:
                        if field == "display" or field in item:
                            result.append(
                                f"{component['binding']}.items."
                                f"{item['id']}.{field}"
                            )

    visual_bindings = bindings_for_doc(doc)
    visual = tuple(binding["path"] for binding in visual_bindings)
    policy_by_path = {
        binding["path"]: binding["policyRef"]
        for binding in visual_bindings
    }
    visual_set = set(visual)
    if any(path not in visual_set for path in result):
        raise ContractError("Phase 1A field is not a registered visual binding")
    result_set = {
        path
        for path in result
        if policy["policyRules"][policy_by_path[path]]["level"]
        == "constrained"
    }
    return tuple(path for path in visual if path in result_set)


__all__ = [
    "bindings_for_doc",
    "parse_binding",
    "phase1a_bindings_for_doc",
]
