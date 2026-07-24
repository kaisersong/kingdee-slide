from __future__ import annotations

import hashlib
import json
import math
import unicodedata
from collections.abc import Mapping
from typing import Any

from kingdee_slide.errors import ContractError

from .types import (
    EditorDoc,
    EditorProvenance,
    EditorState,
    SourceTraceStatus,
    StaticSnapshot,
)


_MAX_SAFE_INTEGER = (2**53) - 1
_MAX_JSON_CONTAINER_DEPTH = 64
_HASH_FIELDS = frozenset({"documentHash", "staticSnapshotHash", "integrityHash"})
_HASH_PATTERN_PREFIX = "sha256:"
_EDITOR_STATES = frozenset(
    {"verified", "validation-required", "verified-after-edit", "integrity-error"}
)
_SOURCE_TRACE_STATUSES = frozenset({"verified", "unverified"})
_STATE_STATUS_PAIRS = frozenset(
    {
        ("verified", "verified"),
        ("validation-required", "unverified"),
        ("verified-after-edit", "verified"),
        ("integrity-error", "verified"),
        ("integrity-error", "unverified"),
    }
)


def _normalize_string(value: str, *, path: str) -> str:
    if any(0xD800 <= ord(character) <= 0xDFFF for character in value):
        raise ContractError(f"non-JSON lone surrogate at {path}")
    return unicodedata.normalize("NFC", value.replace("\r\n", "\n").replace("\r", "\n"))


def _normalize_json(
    value: Any,
    *,
    path: str = "$",
    _active_containers: set[int] | None = None,
    _container_depth: int = 0,
) -> Any:
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, str):
        return _normalize_string(value, path=path)
    if isinstance(value, int):
        if abs(value) > _MAX_SAFE_INTEGER:
            raise ContractError(f"integer exceeds JavaScript safe range at {path}")
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ContractError(f"number must be finite at {path}")
        return value
    if isinstance(value, (list, Mapping)):
        if _container_depth > _MAX_JSON_CONTAINER_DEPTH:
            raise ContractError(
                f"JSON container depth exceeds {_MAX_JSON_CONTAINER_DEPTH} at {path}"
            )
        active = _active_containers if _active_containers is not None else set()
        container_id = id(value)
        if container_id in active:
            raise ContractError(f"JSON container cycle at {path}")
        active.add(container_id)
        try:
            if isinstance(value, list):
                return [
                    _normalize_json(
                        item,
                        path=f"{path}[{index}]",
                        _active_containers=active,
                        _container_depth=_container_depth + 1,
                    )
                    for index, item in enumerate(value)
                ]

            normalized: dict[str, Any] = {}
            original_keys: dict[str, str] = {}
            for raw_key, nested in value.items():
                if not isinstance(raw_key, str):
                    raise ContractError(f"JSON object key must be a string at {path}")
                key = _normalize_string(raw_key, path=f"{path}.<key>")
                if key in normalized:
                    first = original_keys[key]
                    raise ContractError(
                        f"NFC key collision at {path}: {first!r} and {raw_key!r}"
                    )
                original_keys[key] = raw_key
                normalized[key] = _normalize_json(
                    nested,
                    path=f"{path}.{key}",
                    _active_containers=active,
                    _container_depth=_container_depth + 1,
                )
            return normalized
        finally:
            active.remove(container_id)
    raise ContractError(f"non-JSON type at {path}: {type(value).__name__}")


def _utf16_sort_key(value: str) -> bytes:
    return value.encode("utf-16-be")


def _float_to_ecmascript(value: float) -> str:
    if value == 0:
        return "0"

    negative = value < 0
    rendered = repr(abs(value)).lower()
    if "e" in rendered:
        mantissa, exponent_text = rendered.split("e", 1)
        exponent = int(exponent_text)
    else:
        mantissa = rendered
        exponent = 0

    if "." in mantissa:
        whole, fraction = mantissa.split(".", 1)
        digits = whole + fraction
        power = exponent - len(fraction)
    else:
        digits = mantissa
        power = exponent

    digits = digits.lstrip("0") or "0"
    while len(digits) > 1 and digits.endswith("0"):
        digits = digits[:-1]
        power += 1

    magnitude = abs(value)
    if 1e-6 <= magnitude < 1e21:
        decimal_position = len(digits) + power
        if decimal_position <= 0:
            body = "0." + ("0" * -decimal_position) + digits
        elif decimal_position >= len(digits):
            body = digits + ("0" * (decimal_position - len(digits)))
        else:
            body = digits[:decimal_position] + "." + digits[decimal_position:]
    else:
        scientific_exponent = len(digits) - 1 + power
        coefficient = digits[0]
        if len(digits) > 1:
            coefficient += "." + digits[1:]
        exponent_sign = "+" if scientific_exponent >= 0 else ""
        body = f"{coefficient}e{exponent_sign}{scientific_exponent}"

    return ("-" if negative else "") + body


def _serialize_normalized(value: Any) -> str:
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return _float_to_ecmascript(value)
    if isinstance(value, list):
        return "[" + ",".join(_serialize_normalized(item) for item in value) + "]"
    if isinstance(value, dict):
        entries = (
            json.dumps(key, ensure_ascii=False, separators=(",", ":"))
            + ":"
            + _serialize_normalized(value[key])
            for key in sorted(value, key=_utf16_sort_key)
        )
        return "{" + ",".join(entries) + "}"
    raise AssertionError(f"unexpected normalized JSON type: {type(value).__name__}")


def canonical_json_bytes(value: Mapping[str, Any]) -> bytes:
    """Return RFC 8785/JCS-compatible UTF-8 bytes for the shared v1 subset."""

    normalized = _normalize_json(value)
    if not isinstance(normalized, dict):
        raise ContractError("canonical JSON root must be an object")
    return _serialize_normalized(normalized).encode("utf-8")


def serialize_editor_doc_script_data(doc: EditorDoc) -> str:
    """Return safe script-element data, not an HTML element."""

    rendered = canonical_json_bytes(doc).decode("utf-8")
    return (
        rendered.replace("&", "\\u0026")
        .replace("<", "\\u003c")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def _sha256(value: Mapping[str, Any]) -> str:
    return _HASH_PATTERN_PREFIX + hashlib.sha256(canonical_json_bytes(value)).hexdigest()


def _require_hash(value: Any, path: str, *, nullable: bool = False) -> None:
    if nullable and value is None:
        return
    if (
        not isinstance(value, str)
        or not value.startswith(_HASH_PATTERN_PREFIX)
        or len(value) != 71
        or any(character not in "0123456789abcdef" for character in value[7:])
    ):
        raise ContractError(f"{path} must be sha256:<64 lowercase hex>")


def document_hash(doc: EditorDoc) -> str:
    if not isinstance(doc, Mapping):
        raise ContractError("document_hash input must be an object")
    payload = {
        key: value
        for key, value in dict(doc).items()
        if key not in _HASH_FIELDS and key != "provenance"
    }
    return _sha256(payload)


def static_snapshot_hash(snapshot: StaticSnapshot) -> str:
    from .policy import validate_static_snapshot

    validated = validate_static_snapshot(snapshot)
    return _sha256(validated)


def integrity_hash(
    *,
    document_hash_value: str,
    snapshot_hash_value: str,
    editor_state: EditorState,
    source_trace_status: SourceTraceStatus,
    policy_version: int,
    runtime_version: str,
    brand_contract_digest: str,
    provenance: EditorProvenance,
) -> str:
    _require_hash(document_hash_value, "document_hash_value")
    _require_hash(snapshot_hash_value, "snapshot_hash_value")
    _require_hash(brand_contract_digest, "brand_contract_digest")
    if isinstance(policy_version, bool) or not isinstance(policy_version, int) or policy_version < 1:
        raise ContractError("policy_version must be a positive integer")
    if not isinstance(editor_state, str) or editor_state not in _EDITOR_STATES:
        raise ContractError("editor_state is outside the closed EditorState domain")
    if (
        not isinstance(source_trace_status, str)
        or source_trace_status not in _SOURCE_TRACE_STATUSES
    ):
        raise ContractError(
            "source_trace_status is outside the closed SourceTraceStatus domain"
        )
    if (editor_state, source_trace_status) not in _STATE_STATUS_PAIRS:
        raise ContractError("editor_state and source_trace_status combination is invalid")
    if not isinstance(runtime_version, str) or not runtime_version:
        raise ContractError("runtime_version must be a non-empty string")
    if not isinstance(provenance, Mapping):
        raise ContractError("provenance must be an object")

    state = provenance.get("state")
    edit_count = provenance.get("editCount")
    changed_bindings = provenance.get("changedBindings")
    last_verified = provenance.get("lastVerifiedDocumentHash")
    if not isinstance(state, str) or state not in _EDITOR_STATES:
        raise ContractError("provenance.state is outside the closed EditorState domain")
    if state != editor_state:
        raise ContractError("provenance.state must match editor_state")
    if isinstance(edit_count, bool) or not isinstance(edit_count, int) or edit_count < 0:
        raise ContractError("provenance.editCount must be a non-negative integer")
    if not isinstance(changed_bindings, list):
        raise ContractError("provenance.changedBindings must be an array")
    _require_hash(last_verified, "provenance.lastVerifiedDocumentHash", nullable=True)

    normalized_changes: list[dict[str, str]] = []
    for index, item in enumerate(changed_bindings):
        if not isinstance(item, Mapping):
            raise ContractError(f"provenance.changedBindings[{index}] must be an object")
        if set(item) != {"binding", "beforeHash", "afterHash"}:
            raise ContractError(
                f"provenance.changedBindings[{index}] must be a closed object"
            )
        binding = item["binding"]
        if not isinstance(binding, str) or not binding:
            raise ContractError(
                f"provenance.changedBindings[{index}].binding must be text"
            )
        _require_hash(item["beforeHash"], f"changedBindings[{index}].beforeHash")
        _require_hash(item["afterHash"], f"changedBindings[{index}].afterHash")
        normalized_changes.append(dict(item))

    return _sha256(
        {
            "documentHash": document_hash_value,
            "staticSnapshotHash": snapshot_hash_value,
            "editorState": editor_state,
            "sourceTraceStatus": source_trace_status,
            "policyVersion": policy_version,
            "runtimeVersion": runtime_version,
            "brandContractDigest": brand_contract_digest,
            "provenance": {
                "state": state,
                "editCount": edit_count,
                "changedBindings": normalized_changes,
                "lastVerifiedDocumentHash": last_verified,
            },
        }
    )


__all__ = [
    "canonical_json_bytes",
    "document_hash",
    "integrity_hash",
    "serialize_editor_doc_script_data",
    "static_snapshot_hash",
]
