from __future__ import annotations

import importlib
from decimal import Decimal

import pytest

from kingdee_slide.errors import ContractError


def _canonical_module():
    try:
        return importlib.import_module("kingdee_slide.canonical_json")
    except ModuleNotFoundError as exc:
        if exc.name == "kingdee_slide.canonical_json":
            raise AssertionError(
                "TASK_1B0_CANONICAL_JSON_INTERFACE_MISSING"
            ) from None
        raise


def test_neutral_canonical_json_is_single_authority_and_editor_reexports_it():
    neutral = _canonical_module()
    editor_hashes = importlib.import_module("kingdee_slide.editor.hashes")

    assert editor_hashes.canonical_json_bytes is neutral.canonical_json_bytes
    assert editor_hashes._normalize_json is neutral.normalize_json
    assert neutral.canonical_json_bytes(
        {"z": [" second ", " first "], "a": " x\r\ny\rz "}
    ) == b'{"a":" x\\ny\\nz ","z":[" second "," first "]}'


def test_neutral_canonical_json_preserves_literal_task3_vectors():
    canonical_json_bytes = _canonical_module().canonical_json_bytes

    assert canonical_json_bytes({"numbers": [0.0, -0.0, 1e-7, 1e20, 1e21]}) == (
        b'{"numbers":[0,0,1e-7,100000000000000000000,1e+21]}'
    )
    assert canonical_json_bytes({"\U0001f600": 1, "\ufffd": 2}) == (
        '{"😀":1,"�":2}'.encode("utf-8")
    )


def test_normalize_json_public_signature_and_reused_container_contract():
    normalize_json = _canonical_module().normalize_json
    shared = {"value": "e\u0301\r\nline"}

    assert normalize_json({"a": shared, "b": shared}) == {
        "a": {"value": "é\nline"},
        "b": {"value": "é\nline"},
    }
    assert normalize_json("e\u0301", path="$.label") == "é"


@pytest.mark.parametrize(
    ("value", "message"),
    [
        ({"e\u0301": 1, "é": 2}, "collision"),
        ({"value": "\ud800"}, "surrogate"),
        ({"value": Decimal("1.0")}, "non-JSON"),
        ({"value": 2**53}, "safe"),
        ({"value": -(2**53)}, "safe"),
        ({"value": float("nan")}, "finite"),
        ({"value": float("inf")}, "finite"),
        ({"value": (1, 2)}, "non-JSON"),
        ({1: "bad key"}, "key"),
    ],
)
def test_neutral_canonical_json_rejects_closed_negative_vectors(value, message: str):
    with pytest.raises(ContractError, match=message):
        _canonical_module().canonical_json_bytes(value)


def test_neutral_canonical_json_rejects_cycle_and_excessive_depth_with_paths():
    canonical_json_bytes = _canonical_module().canonical_json_bytes
    cyclic: dict[str, object] = {}
    cyclic["self"] = cyclic
    with pytest.raises(ContractError, match=r"cycle.*\$\.self"):
        canonical_json_bytes(cyclic)

    root: dict[str, object] = {}
    cursor = root
    for index in range(70):
        child: dict[str, object] = {}
        cursor[f"level{index}"] = child
        cursor = child
    with pytest.raises(ContractError, match=r"depth.*\$\.level0"):
        canonical_json_bytes(root)


@pytest.mark.parametrize("root", [None, [], "text", 1])
def test_canonical_json_bytes_requires_object_root(root):
    with pytest.raises(ContractError, match="root.*object"):
        _canonical_module().canonical_json_bytes(root)
