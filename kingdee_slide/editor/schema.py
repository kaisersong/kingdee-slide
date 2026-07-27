from __future__ import annotations

import json
import posixpath
import re
import unicodedata
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError, ValidationError

from kingdee_slide.errors import ContractError

from .hashes import _normalize_json, canonical_json_bytes
from .source_map import iter_component_leaf_bindings, source_binding_map
from .types import EditorDoc


_SCHEMA_PATH = Path(__file__).with_name("schema-v1.json")
_STABLE_ID = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
_EXTENSION_NAMESPACE = re.compile(
    r"^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?"
    r"(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)+$"
)
_FORBIDDEN_JSON_KEYS = frozenset(
    {
        "__proto__",
        "prototype",
        "constructor",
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
_PROVENANCE_FIELDS = frozenset(
    {
        "state",
        "browserCheck",
        "generatedAt",
        "generatedBy",
        "lastVerifiedAt",
        "lastVerifiedDocumentHash",
        "lastVerifiedArtifactHash",
        "editedAt",
        "editCount",
        "changedBindings",
    }
)


def _decode_editor_doc_json(raw: bytes) -> Mapping[str, Any]:
    """Decode the sole strict JSON byte boundary used by future HTML parsers."""

    if not isinstance(raw, bytes):
        raise ContractError("EditorDoc JSON input must be bytes")
    if raw.startswith(b"\xef\xbb\xbf"):
        raise ContractError("EditorDoc JSON must not contain a UTF-8 BOM")
    try:
        text = raw.decode("utf-8", errors="strict")
    except UnicodeDecodeError as exc:
        raise ContractError("invalid UTF-8 in EditorDoc JSON") from exc

    def reject_constant(value: str) -> None:
        raise ContractError(f"number must be finite: {value}")

    def object_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        normalized_seen: dict[str, str] = {}
        for key, value in pairs:
            if key in result:
                raise ContractError(f"duplicate JSON key: {key}")
            normalized = unicodedata.normalize(
                "NFC", key.replace("\r\n", "\n").replace("\r", "\n")
            )
            if normalized in normalized_seen:
                raise ContractError(
                    "NFC key collision: "
                    f"{normalized_seen[normalized]!r} and {key!r}"
                )
            normalized_seen[normalized] = key
            result[key] = value
        return result

    try:
        decoded = json.loads(
            text,
            object_pairs_hook=object_pairs,
            parse_constant=reject_constant,
        )
    except ContractError:
        raise
    except RecursionError as exc:
        raise ContractError("EditorDoc JSON nesting exceeds supported depth") from exc
    except json.JSONDecodeError as exc:
        raise ContractError(f"invalid EditorDoc JSON: {exc.msg}") from exc
    except ValueError as exc:
        raise ContractError("invalid number in EditorDoc JSON") from exc

    try:
        normalized = _normalize_json(decoded)
    except RecursionError as exc:
        raise ContractError("EditorDoc JSON nesting exceeds supported depth") from exc
    if not isinstance(normalized, Mapping):
        raise ContractError("EditorDoc JSON root must be an object")
    return normalized


def _load_editor_schema(path: str | Path | None = None) -> Mapping[str, Any]:
    schema_path = Path(path) if path is not None else _SCHEMA_PATH
    try:
        raw = schema_path.read_bytes()
    except OSError as exc:
        raise ContractError(f"cannot load EditorDoc schema: {schema_path}") from exc
    schema = _decode_editor_doc_json(raw)
    try:
        Draft202012Validator.check_schema(schema)
    except SchemaError as exc:
        raise ContractError(f"invalid EditorDoc schema: {exc.message}") from exc
    return schema


def _schema_error(error: ValidationError) -> ContractError:
    path = "$"
    if error.absolute_path:
        path += "".join(
            f"[{item}]" if isinstance(item, int) else f".{item}"
            for item in error.absolute_path
        )
    if error.validator == "additionalProperties":
        return ContractError(f"additional property violates closed schema at {path}")
    if error.validator == "required":
        return ContractError(f"required field missing at {path}: {error.message}")
    if error.validator == "pattern":
        label = "binding" if str(error.absolute_path[-1]) == "binding" else "identity"
        return ContractError(f"invalid {label} at {path}: {error.instance!r}")
    return ContractError(f"schema violation at {path}: {error.message}")


def _reject_forbidden_json_keys(value: Any, *, path: str) -> None:
    if isinstance(value, Mapping):
        for key, nested in value.items():
            lowered = key.lower()
            if lowered in _FORBIDDEN_JSON_KEYS or lowered.startswith("on"):
                raise ContractError(f"forbidden executable/prototype key at {path}: {key}")
            _reject_forbidden_json_keys(nested, path=f"{path}.{key}")
    elif isinstance(value, list):
        for index, nested in enumerate(value):
            _reject_forbidden_json_keys(nested, path=f"{path}[{index}]")


def _extension_stats(value: Any, *, depth: int = 1) -> tuple[int, int]:
    if depth > 8:
        raise ContractError("extensions exceed maximum depth 8")
    nodes = 1
    if isinstance(value, Mapping):
        for nested in value.values():
            child_nodes, _ = _extension_stats(nested, depth=depth + 1)
            nodes += child_nodes
    elif isinstance(value, list):
        for nested in value:
            child_nodes, _ = _extension_stats(nested, depth=depth + 1)
            nodes += child_nodes
    return nodes, depth


def _validate_extensions(extensions: Mapping[str, Any]) -> None:
    total_nodes = 1
    for namespace, value in extensions.items():
        if not _EXTENSION_NAMESPACE.fullmatch(namespace):
            raise ContractError(
                f"extensions key must be a reverse-domain namespace: {namespace}"
            )
        _reject_forbidden_json_keys(value, path=f"extensions.{namespace}")
        nodes, _ = _extension_stats(value)
        total_nodes += nodes
    if total_nodes > 1000:
        raise ContractError("extensions exceed maximum node count 1000")
    if len(canonical_json_bytes(extensions)) > 64 * 1024:
        raise ContractError("extensions exceed 64 KiB canonical byte limit")


def _validate_stable_identity(value: Any, path: str) -> str:
    if not isinstance(value, str) or not _STABLE_ID.fullmatch(value):
        raise ContractError(f"invalid identity at {path}")
    return value


def _walk_item_ids(
    value: Any,
    *,
    path: str,
    register_identity,
) -> None:
    if isinstance(value, Mapping):
        if "id" in value:
            identity = _validate_stable_identity(value["id"], f"{path}.id")
            register_identity(identity, f"{path}.id")
        for key, nested in value.items():
            _walk_item_ids(
                nested,
                path=f"{path}.{key}",
                register_identity=register_identity,
            )
    elif isinstance(value, list):
        for index, nested in enumerate(value):
            if isinstance(nested, Mapping) and "id" not in nested:
                raise ContractError(f"missing identity at {path}[{index}].id")
            _walk_item_ids(
                nested,
                path=f"{path}[{index}]",
                register_identity=register_identity,
            )


def _lexical_asset_url_key(value: str) -> str:
    if value.startswith("data:"):
        return value
    try:
        parts = urlsplit(value)
    except ValueError as exc:
        raise ContractError("invalid asset URL for lexical normalization") from exc
    normalized_path = posixpath.normpath(parts.path) if parts.path else ""
    if normalized_path == ".":
        normalized_path = ""
    return urlunsplit(
        (parts.scheme, parts.netloc, normalized_path, parts.query, parts.fragment)
    )


def _validate_editor_doc(
    value: Mapping[str, Any],
    policy_registry: Mapping[str, Any],
    snapshot_contract: Mapping[str, Any],
) -> EditorDoc:
    if not isinstance(value, Mapping):
        raise ContractError("EditorDoc must be an object")
    normalized = _normalize_json(value)
    assert isinstance(normalized, dict)

    validator = Draft202012Validator(_load_editor_schema())
    errors = sorted(validator.iter_errors(normalized), key=lambda item: list(item.path))
    if errors:
        raise _schema_error(errors[0])

    metadata = normalized["metadata"]
    year = metadata.get("year")
    if year is not None and type(year) is not int:
        raise ContractError("metadata.year must be an integer or null")
    if metadata.get("year") is not None and normalized["scenario"] != "meeting-report":
        raise ContractError("metadata.year is only allowed for meeting-report")
    if set(normalized["provenance"]) != _PROVENANCE_FIELDS:
        raise ContractError("provenance must be a closed object with all v1 fields")

    from .policy import _resolve_editor_policy

    policy = _resolve_editor_policy(
        normalized,
        policy_registry,
        snapshot_contract,
    )
    allowed_component_types = frozenset(policy["allowedComponentTypes"])

    identities: dict[str, str] = {}
    bindings: dict[str, str] = {}
    leaf_binding_owners: dict[str, list[str]] = {}

    def register_identity(identity: str, path: str) -> None:
        first = identities.get(identity)
        if first is not None:
            raise ContractError(
                f"duplicate identity: {identity} at {path}; first seen at {first}"
            )
        identities[identity] = path

    def register_binding(binding: str, path: str) -> None:
        first = bindings.get(binding)
        if first is not None:
            raise ContractError(
                f"duplicate binding: {binding} at {path}; first seen at {first}"
            )
        bindings[binding] = path

    def register_leaf_binding(binding: str, path: str) -> None:
        owners = leaf_binding_owners.setdefault(binding, [])
        owners.append(path)
        if len(owners) != 1:
            raise ContractError(
                f"ambiguous leaf binding candidate: {binding}; owners: {owners}"
            )
        register_binding(binding, path)

    register_identity(normalized["documentId"], "$.documentId")

    source_ids: set[str] = set()
    for index, source in enumerate(normalized["sources"]):
        source_id = source["id"]
        register_identity(source_id, f"$.sources[{index}].id")
        source_ids.add(source_id)

    asset_by_id: dict[str, Mapping[str, Any]] = {}
    asset_urls: set[str] = set()
    bundle_to_manifest: dict[str, str] = {}
    manifest_to_bundle: dict[str, str] = {}
    for index, asset in enumerate(normalized["assets"]):
        path = f"$.assets[{index}]"
        asset_id = asset["id"]
        register_identity(asset_id, f"{path}.id")
        asset_by_id[asset_id] = asset
        asset_url_key = _lexical_asset_url_key(asset["url"])
        if asset_url_key in asset_urls:
            raise ContractError(f"duplicate asset url: {asset['url']}")
        asset_urls.add(asset_url_key)
        manifest_ref = asset["manifestRef"]
        if asset["sidecar"]:
            if not asset["bundleId"] or not manifest_ref:
                raise ContractError(f"sidecar asset requires bundleId and manifestRef at {path}")
            bundle_id = asset["bundleId"]
            prior_manifest = bundle_to_manifest.setdefault(bundle_id, manifest_ref)
            prior_bundle = manifest_to_bundle.setdefault(manifest_ref, bundle_id)
            if prior_manifest != manifest_ref or prior_bundle != bundle_id:
                raise ContractError(
                    "sidecar bundleId and manifestRef must form a one-to-one mapping"
                )
        elif asset["bundleId"] is not None or manifest_ref is not None:
            raise ContractError(
                f"inline asset cannot declare bundleId or manifestRef at {path}"
            )

    for slide_index, slide in enumerate(normalized["slides"]):
        slide_path = f"$.slides[{slide_index}]"
        slide_id = slide["id"]
        register_identity(slide_id, f"{slide_path}.id")
        register_identity(slide["semanticKey"], f"{slide_path}.semanticKey")

        title = slide["title"]
        if title["binding"] != f"{slide_id}.title":
            raise ContractError(f"title binding must be related to slide id at {slide_path}")
        role_policy = policy["slideTextPolicyRefs"][slide["role"]]
        if title["policyRef"] != role_policy["title"]:
            raise ContractError(
                f"title policy ref does not match slide role at {slide_path}"
            )
        register_leaf_binding(title["binding"], f"{slide_path}.title.binding")

        subtitle = slide["subtitle"]
        if subtitle is not None:
            if subtitle["binding"] != f"{slide_id}.subtitle":
                raise ContractError(
                    f"subtitle binding must be related to slide id at {slide_path}"
                )
            if subtitle["policyRef"] != role_policy["subtitle"]:
                raise ContractError(
                    f"subtitle policy ref does not match slide role at {slide_path}"
                )
            register_leaf_binding(
                subtitle["binding"], f"{slide_path}.subtitle.binding"
            )

        for source_ref in slide["sourceRefs"]:
            if source_ref not in source_ids:
                raise ContractError(f"unknown source ref: {source_ref}")

        for component_index, component in enumerate(slide["components"]):
            component_path = f"{slide_path}.components[{component_index}]"
            component_id = component["id"]
            register_identity(component_id, f"{component_path}.id")
            component_type = component["type"]
            if component_type == "simple-table":
                raise ContractError(
                    "structured_simple_table_unsupported: simple-table is not "
                    "supported by structured schema v1"
                )
            if component_type not in allowed_component_types:
                raise ContractError(f"unknown structured component type: {component_type}")
            if component["binding"] != component_id:
                raise ContractError(
                    f"component binding must equal component id at {component_path}"
                )
            register_binding(component["binding"], f"{component_path}.binding")
            expected_component_policy = policy["componentPolicyRefs"][component_type]
            if component["policyRef"] != expected_component_policy:
                raise ContractError(
                    f"component policy ref does not match type at {component_path}"
                )
            for source_ref in component["sourceRefs"]:
                if source_ref not in source_ids:
                    raise ContractError(f"unknown source ref: {source_ref}")

            data = component["data"]
            _reject_forbidden_json_keys(data, path=f"{component_path}.data")
            _walk_item_ids(
                data,
                path=f"{component_path}.data",
                register_identity=register_identity,
            )
            for leaf_binding, leaf_path in iter_component_leaf_bindings(
                data,
                component_binding=component["binding"],
                path=f"{component_path}.data",
            ):
                register_leaf_binding(leaf_binding, leaf_path)
            if component_type in {"image", "video"}:
                asset_id = data.get("assetId")
                if not isinstance(asset_id, str) or asset_id not in asset_by_id:
                    raise ContractError(
                        f"unknown or missing asset reference at {component_path}.data.assetId"
                    )
                if asset_by_id[asset_id]["kind"] != component_type:
                    raise ContractError(
                        f"asset kind must match component type at "
                        f"{component_path}.data.assetId"
                    )
                if component_type == "video":
                    for field, kind in (
                        ("posterAssetId", "poster"),
                        ("captionsAssetId", "captions"),
                    ):
                        optional_asset_id = data.get(field)
                        if optional_asset_id is None:
                            continue
                        if (
                            not isinstance(optional_asset_id, str)
                            or optional_asset_id not in asset_by_id
                            or asset_by_id[optional_asset_id]["kind"] != kind
                        ):
                            raise ContractError(
                                f"asset kind must match {field} at "
                                f"{component_path}.data.{field}"
                            )

    changed_binding_names: set[str] = set()
    for index, changed in enumerate(normalized["provenance"]["changedBindings"]):
        binding = changed["binding"]
        if binding in changed_binding_names:
            raise ContractError(
                f"duplicate binding in provenance.changedBindings[{index}]: {binding}"
            )
        changed_binding_names.add(binding)
        owners = leaf_binding_owners.get(binding, [])
        if len(owners) != 1:
            raise ContractError(
                f"unknown or ambiguous binding in provenance.changedBindings[{index}]: "
                f"{binding}"
            )

    _validate_extensions(normalized["extensions"])
    source_binding_map(normalized)
    from .compiler import (
        _fragment_reconciles,
        editor_doc_to_fragment_partitions,
    )

    partitions = editor_doc_to_fragment_partitions(
        normalized["fragmentPartitions"]
    )
    _fragment_reconciles(normalized, partitions)
    return normalized


def validate_editor_doc(value: Mapping[str, Any]) -> EditorDoc:
    from .policy import _load_production_editor_authority

    policy_registry, snapshot_contract = _load_production_editor_authority()
    return _validate_editor_doc(
        value,
        policy_registry,
        snapshot_contract,
    )


__all__ = ["validate_editor_doc"]
