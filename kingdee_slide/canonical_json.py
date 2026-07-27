from __future__ import annotations

from collections.abc import Mapping
import json
import math
from typing import Any, TypeAlias
import unicodedata

from .errors import ContractError


JsonValue: TypeAlias = None | bool | int | float | str | list["JsonValue"] | dict[str, "JsonValue"]
_MAX_SAFE_INTEGER = (2**53) - 1
_MAX_JSON_CONTAINER_DEPTH = 64


def _normalize_string(value: str, *, path: str) -> str:
    if any(0xD800 <= ord(character) <= 0xDFFF for character in value):
        raise ContractError(f"non-JSON lone surrogate at {path}")
    return unicodedata.normalize(
        "NFC",
        value.replace("\r\n", "\n").replace("\r", "\n"),
    )


def _normalize_json(
    value: Any,
    *,
    path: str,
    active_containers: set[int],
    container_depth: int,
) -> JsonValue:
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
        if container_depth > _MAX_JSON_CONTAINER_DEPTH:
            raise ContractError(
                f"JSON container depth exceeds {_MAX_JSON_CONTAINER_DEPTH} at {path}"
            )
        container_id = id(value)
        if container_id in active_containers:
            raise ContractError(f"JSON container cycle at {path}")
        active_containers.add(container_id)
        try:
            if isinstance(value, list):
                return [
                    _normalize_json(
                        item,
                        path=f"{path}[{index}]",
                        active_containers=active_containers,
                        container_depth=container_depth + 1,
                    )
                    for index, item in enumerate(value)
                ]

            normalized: dict[str, JsonValue] = {}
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
                    active_containers=active_containers,
                    container_depth=container_depth + 1,
                )
            return normalized
        finally:
            active_containers.remove(container_id)
    raise ContractError(f"non-JSON type at {path}: {type(value).__name__}")


def normalize_json(value: Any, *, path: str = "$") -> JsonValue:
    return _normalize_json(
        value,
        path=path,
        active_containers=set(),
        container_depth=0,
    )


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


def _serialize_normalized(value: JsonValue) -> str:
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
    normalized = normalize_json(value)
    if not isinstance(normalized, dict):
        raise ContractError("canonical JSON root must be an object")
    return _serialize_normalized(normalized).encode("utf-8")
