from __future__ import annotations

import copy
import hashlib
import importlib
import inspect
import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from kingdee_slide.errors import ContractError


FIXTURES = Path(__file__).with_name("fixtures")
TEST_POLICY = FIXTURES / "test-only-policy-v1.json"
TEST_SNAPSHOT = FIXTURES / "test-only-snapshot-contract-v1.json"


def _fixture(name: str = "minimal-editor-doc.json") -> dict[str, Any]:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def _api(module_name: str, name: str):
    try:
        module = importlib.import_module(module_name)
    except ModuleNotFoundError:
        module = None
    value = getattr(module, name, None) if module is not None else None
    assert callable(value), f"{name} must exist to enforce canonical/hash behavior"
    return value


def _canonical(value: Any) -> bytes:
    return _api("kingdee_slide.editor.hashes", "canonical_json_bytes")(value)


def _strict_decode(raw: bytes):
    return _api("kingdee_slide.editor.schema", "_decode_editor_doc_json")(raw)


def _validate_test_document(value: dict[str, Any]):
    registry, snapshot = _api(
        "kingdee_slide.editor.policy", "_load_editor_authority"
    )(TEST_POLICY, TEST_SNAPSHOT)
    validate = _api(
        "kingdee_slide.editor.schema", "_validate_editor_doc"
    )
    if len(inspect.signature(validate).parameters) == 2:
        return validate(value, registry)
    return validate(value, registry, snapshot)


def _snapshot() -> dict[str, Any]:
    return {
        "contractVersion": 1,
        "slides": [
            {
                "id": "slide-performance",
                "role": "content",
                "layout": "wide",
                "components": [{"id": "component-kpis", "type": "metrics"}],
                "bindings": [
                    {
                        "path": "slide-performance.title",
                        "policyRef": "content-title",
                        "value": "增长来自聚焦",
                    }
                ],
                "derived": [],
                "locked": [{"key": "classification", "text": "内部公开"}],
                "attributes": [
                    {
                        "path": "slide-performance",
                        "name": "data-role",
                        "value": "content",
                    }
                ],
            }
        ],
    }


def test_canonical_golden_vectors_match_rfc8785_and_sha256():
    golden = json.loads((FIXTURES / "canonical-hashes.json").read_text(encoding="utf-8"))
    assert golden["contract"] == "rfc8785-jcs-ieee754-nfc-v1"
    for vector in golden["vectors"]:
        value = _strict_decode(vector["inputJson"].encode("utf-8"))
        actual = _canonical(value)
        assert actual.decode("utf-8") == vector["canonical"], vector["name"]
        assert hashlib.sha256(actual).hexdigest() == vector["sha256"], vector["name"]


def test_canonical_json_preserves_array_order_business_spaces_and_normalizes_newlines():
    value = {"z": [" second ", " first "], "a": " x\r\ny\rz "}
    assert _canonical(value) == b'{"a":" x\\ny\\nz ","z":[" second "," first "]}'


def test_canonical_json_rejects_nfc_key_collision_lone_surrogate_decimal_and_unsafe_int():
    invalid_values = [
        {"e\u0301": 1, "é": 2},
        {"value": "\ud800"},
        {"value": Decimal("1.0")},
        {"value": 2**53},
        {"value": -(2**53)},
        {"value": float("nan")},
        {"value": float("inf")},
    ]
    for value in invalid_values:
        with pytest.raises(ContractError):
            _canonical(value)


@pytest.mark.parametrize(
    "value",
    [
        {"value": (1, 2)},
        {"value": {1, 2}},
        {"value": b"bytes"},
        {1: "non-string-key"},
    ],
)
def test_canonical_json_rejects_non_json_containers_bytes_and_non_string_keys(value):
    with pytest.raises(ContractError, match="JSON|key|type"):
        _canonical(value)


def test_canonical_json_rejects_cycles_and_excessive_container_depth():
    cyclic: dict[str, Any] = {}
    cyclic["self"] = cyclic
    with pytest.raises(ContractError, match="cycle"):
        _canonical(cyclic)

    root: dict[str, Any] = {}
    cursor = root
    for index in range(70):
        child: dict[str, Any] = {}
        cursor[f"level{index}"] = child
        cursor = child
    with pytest.raises(ContractError, match="depth"):
        _canonical(root)


def test_canonical_json_allows_reused_non_cyclic_containers():
    shared = {"value": 1}
    assert _canonical({"a": shared, "b": shared}) == (
        b'{"a":{"value":1},"b":{"value":1}}'
    )


def test_editor_hashes_reexports_the_neutral_canonical_authority():
    try:
        neutral = importlib.import_module("kingdee_slide.canonical_json")
    except ModuleNotFoundError as exc:
        if exc.name == "kingdee_slide.canonical_json":
            raise AssertionError(
                "TASK_1B0_CANONICAL_JSON_INTERFACE_MISSING"
            ) from None
        raise
    editor_hashes = importlib.import_module("kingdee_slide.editor.hashes")

    assert editor_hashes.canonical_json_bytes is neutral.canonical_json_bytes
    assert editor_hashes._normalize_json is neutral.normalize_json


def test_strict_decoder_converts_parser_recursion_to_contract_error():
    raw = b'{"x":' + (b"[" * 2000) + b"0" + (b"]" * 2000) + b"}"
    with pytest.raises(ContractError, match="depth|recursion"):
        _strict_decode(raw)


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        (b"\xef\xbb\xbf{}", "BOM"),
        (b'{"a":1,"a":2}', "duplicate"),
        ('{"é":1,"é":2}'.encode("utf-8"), "collision"),
        (b'{"x":NaN}', "finite"),
        (b'{"x":"\xff"}', "UTF-8"),
        (b'{"x":' + (b"1" * 5000) + b"}", "number|integer|JSON"),
    ],
)
def test_strict_bytes_decoder_rejects_lossy_or_ambiguous_json(raw: bytes, message: str):
    with pytest.raises(ContractError, match=message):
        _strict_decode(raw)


def test_script_data_serializer_blocks_script_svg_ampersand_and_unicode_separators():
    document = _fixture()
    payload = "</script><svg onload=x>&\u2028\u2029"
    document["extensions"] = {"com.example.payload": payload}
    serialize = _api("kingdee_slide.editor.hashes", "serialize_editor_doc_script_data")

    serialized = serialize(_validate_test_document(document))

    assert "</script>" not in serialized.lower()
    assert "<svg" not in serialized.lower()
    assert "&" not in serialized
    assert "\u2028" not in serialized
    assert "\u2029" not in serialized
    assert "\\u003c/script>" in serialized
    assert "\\u003csvg" in serialized
    assert "\\u0026" in serialized
    assert json.loads(serialized)["extensions"]["com.example.payload"] == payload


def test_document_hash_has_one_content_domain_and_ignores_all_hashes_and_provenance():
    function = _api("kingdee_slide.editor.hashes", "document_hash")
    document = _fixture()
    baseline = function(document)
    assert baseline.startswith("sha256:") and len(baseline) == 71

    excluded = copy.deepcopy(document)
    excluded["documentHash"] = "sha256:" + ("1" * 64)
    excluded["staticSnapshotHash"] = "sha256:" + ("2" * 64)
    excluded["integrityHash"] = "sha256:" + ("3" * 64)
    excluded["provenance"]["generatedAt"] = "2099-01-01T00:00:00Z"
    excluded["provenance"]["editCount"] = 999
    assert function(excluded) == baseline

    for field, value in [
        ("revision", 1),
        ("runtimeVersion", "1.0.1"),
        ("brandProfile", "kingdee-standard-v1"),
    ]:
        changed = copy.deepcopy(document)
        changed[field] = value
        assert function(changed) != baseline

    changed = copy.deepcopy(document)
    changed["extensions"] = {"com.example.changed": True}
    assert function(changed) != baseline


@pytest.mark.parametrize("value", [None, "x", 3, []])
def test_document_hash_rejects_non_object_roots(value: object):
    with pytest.raises(ContractError, match="document|object"):
        _api("kingdee_slide.editor.hashes", "document_hash")(value)


def test_static_snapshot_hash_uses_controlled_contract_and_array_order_not_outer_html():
    function = _api("kingdee_slide.editor.hashes", "static_snapshot_hash")
    snapshot = _snapshot()
    baseline = function(snapshot)
    assert baseline.startswith("sha256:") and len(baseline) == 71

    changed = copy.deepcopy(snapshot)
    changed["slides"][0]["bindings"].append(
        {"path": "component-kpis", "policyRef": "metrics-data-v1", "value": {"x": 1}}
    )
    assert function(changed) != baseline
    reversed_order = copy.deepcopy(changed)
    reversed_order["slides"][0]["bindings"].reverse()
    assert function(reversed_order) != function(changed)

    with pytest.raises(ContractError, match="outerHTML|additional|unknown"):
        function({"contractVersion": 1, "slides": [], "outerHTML": "<main></main>"})


def test_integrity_hash_binds_state_and_non_clock_provenance_but_not_wall_clock():
    function = _api("kingdee_slide.editor.hashes", "integrity_hash")
    provenance = _fixture()["provenance"]
    kwargs = {
        "document_hash_value": "sha256:" + ("1" * 64),
        "snapshot_hash_value": "sha256:" + ("2" * 64),
        "editor_state": "verified",
        "source_trace_status": "verified",
        "policy_version": 1,
        "runtime_version": "1.0.0",
        "brand_contract_digest": "sha256:" + ("3" * 64),
        "provenance": provenance,
    }
    baseline = function(**kwargs)
    assert baseline.startswith("sha256:") and len(baseline) == 71

    for key, value in [
        ("document_hash_value", "sha256:" + ("4" * 64)),
        ("snapshot_hash_value", "sha256:" + ("5" * 64)),
        ("editor_state", "validation-required"),
        ("source_trace_status", "unverified"),
        ("policy_version", 2),
        ("runtime_version", "1.0.1"),
        ("brand_contract_digest", "sha256:" + ("6" * 64)),
    ]:
        changed = copy.deepcopy(kwargs)
        changed[key] = value
        if key == "editor_state":
            changed["provenance"]["state"] = value
            changed["source_trace_status"] = "unverified"
        elif key == "source_trace_status":
            changed["editor_state"] = "validation-required"
            changed["provenance"]["state"] = "validation-required"
        assert function(**changed) != baseline

    for field, value in [
        ("editCount", 1),
        (
            "changedBindings",
            [
                {
                    "binding": "slide-performance.title",
                    "beforeHash": "sha256:" + ("7" * 64),
                    "afterHash": "sha256:" + ("8" * 64),
                }
            ],
        ),
        ("lastVerifiedDocumentHash", "sha256:" + ("9" * 64)),
    ]:
        changed = copy.deepcopy(kwargs)
        changed["provenance"][field] = value
        assert function(**changed) != baseline

    clock_only = copy.deepcopy(kwargs)
    clock_only["provenance"]["generatedAt"] = "2099-01-01T00:00:00Z"
    clock_only["provenance"]["editedAt"] = "2099-01-01T00:00:01Z"
    assert function(**clock_only) == baseline


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("editor_state", "arbitrary"),
        ("editor_state", []),
        ("source_trace_status", "partial"),
        ("source_trace_status", []),
    ],
)
def test_integrity_hash_rejects_unknown_state_domains(field: str, value: object):
    function = _api("kingdee_slide.editor.hashes", "integrity_hash")
    provenance = _fixture()["provenance"]
    kwargs = {
        "document_hash_value": "sha256:" + ("1" * 64),
        "snapshot_hash_value": "sha256:" + ("2" * 64),
        "editor_state": "verified",
        "source_trace_status": "verified",
        "policy_version": 1,
        "runtime_version": "1.0.0",
        "brand_contract_digest": "sha256:" + ("3" * 64),
        "provenance": provenance,
    }
    kwargs[field] = value
    with pytest.raises(ContractError, match="state|status"):
        function(**kwargs)


@pytest.mark.parametrize(
    ("editor_state", "source_trace_status"),
    [
        ("verified", "verified"),
        ("verified-after-edit", "verified"),
        ("validation-required", "unverified"),
        ("integrity-error", "verified"),
        ("integrity-error", "unverified"),
    ],
)
def test_integrity_hash_accepts_the_complete_coherent_state_status_domain(
    editor_state: str, source_trace_status: str
):
    function = _api("kingdee_slide.editor.hashes", "integrity_hash")
    provenance = _fixture()["provenance"]
    provenance["state"] = editor_state

    value = function(
        document_hash_value="sha256:" + ("1" * 64),
        snapshot_hash_value="sha256:" + ("2" * 64),
        editor_state=editor_state,
        source_trace_status=source_trace_status,
        policy_version=1,
        runtime_version="1.0.0",
        brand_contract_digest="sha256:" + ("3" * 64),
        provenance=provenance,
    )
    assert value.startswith("sha256:") and len(value) == 71


def test_integrity_hash_rejects_provenance_state_mismatch():
    function = _api("kingdee_slide.editor.hashes", "integrity_hash")
    provenance = _fixture()["provenance"]
    with pytest.raises(ContractError, match="state.*match|mismatch"):
        function(
            document_hash_value="sha256:" + ("1" * 64),
            snapshot_hash_value="sha256:" + ("2" * 64),
            editor_state="validation-required",
            source_trace_status="unverified",
            policy_version=1,
            runtime_version="1.0.0",
            brand_contract_digest="sha256:" + ("3" * 64),
            provenance=provenance,
        )


def test_integrity_hash_rejects_non_text_provenance_state():
    function = _api("kingdee_slide.editor.hashes", "integrity_hash")
    provenance = _fixture()["provenance"]
    provenance["state"] = []

    with pytest.raises(ContractError, match="provenance.state"):
        function(
            document_hash_value="sha256:" + ("1" * 64),
            snapshot_hash_value="sha256:" + ("2" * 64),
            editor_state="verified",
            source_trace_status="verified",
            policy_version=1,
            runtime_version="1.0.0",
            brand_contract_digest="sha256:" + ("3" * 64),
            provenance=provenance,
        )


@pytest.mark.parametrize("provenance", [None, [], "x", 3])
def test_integrity_hash_rejects_non_object_provenance(provenance: object):
    with pytest.raises(ContractError, match="provenance.*object"):
        _api("kingdee_slide.editor.hashes", "integrity_hash")(
            document_hash_value="sha256:" + ("1" * 64),
            snapshot_hash_value="sha256:" + ("2" * 64),
            editor_state="verified",
            source_trace_status="verified",
            policy_version=1,
            runtime_version="1.0.0",
            brand_contract_digest="sha256:" + ("3" * 64),
            provenance=provenance,
        )


@pytest.mark.parametrize(
    ("editor_state", "source_trace_status"),
    [
        ("validation-required", "verified"),
        ("verified-after-edit", "unverified"),
    ],
)
def test_integrity_hash_rejects_incoherent_state_status_pairs(
    editor_state: str, source_trace_status: str
):
    function = _api("kingdee_slide.editor.hashes", "integrity_hash")
    provenance = _fixture()["provenance"]
    provenance["state"] = editor_state

    with pytest.raises(ContractError, match="state|status|combination"):
        function(
            document_hash_value="sha256:" + ("1" * 64),
            snapshot_hash_value="sha256:" + ("2" * 64),
            editor_state=editor_state,
            source_trace_status=source_trace_status,
            policy_version=1,
            runtime_version="1.0.0",
            brand_contract_digest="sha256:" + ("3" * 64),
            provenance=provenance,
        )


@pytest.mark.parametrize(
    "mutator",
    [
        lambda value: value.__setitem__("contractVersion", 1.0),
        lambda value: value["slides"][0].__setitem__("role", "Content"),
        lambda value: value["slides"][0].__setitem__("layout", "Not Valid"),
        lambda value: value["slides"][0]["components"][0].__setitem__("id", "Bad Id"),
        lambda value: value["slides"][0]["bindings"][0].__setitem__("path", "bad/path"),
        lambda value: value["slides"][0]["bindings"][0].__setitem__(
            "policyRef", "Bad Policy"
        ),
        lambda value: value["slides"][0]["components"].append(
            copy.deepcopy(value["slides"][0]["components"][0])
        ),
        lambda value: value["slides"][0]["bindings"].append(
            copy.deepcopy(value["slides"][0]["bindings"][0])
        ),
    ],
)
def test_static_snapshot_rejects_invalid_or_duplicate_contract_identity(mutator):
    snapshot = _snapshot()
    mutator(snapshot)
    with pytest.raises(ContractError, match="StaticSnapshot|identity|binding|duplicate"):
        _api("kingdee_slide.editor.hashes", "static_snapshot_hash")(snapshot)


def test_static_snapshot_uniqueness_is_deck_wide_and_shared_across_binding_domains():
    snapshot = _snapshot()
    duplicate_slide = copy.deepcopy(snapshot["slides"][0])
    duplicate_slide["id"] = "slide-second"
    snapshot["slides"].append(duplicate_slide)
    with pytest.raises(ContractError, match="duplicate identity|duplicate binding"):
        _api("kingdee_slide.editor.hashes", "static_snapshot_hash")(snapshot)

    snapshot = _snapshot()
    snapshot["slides"][0]["derived"].append(
        {
            "path": snapshot["slides"][0]["bindings"][0]["path"],
            "derivedFrom": "component-kpis",
            "value": "derived",
        }
    )
    with pytest.raises(ContractError, match="duplicate binding"):
        _api("kingdee_slide.editor.hashes", "static_snapshot_hash")(snapshot)


def test_four_hash_domain_negative_vectors_do_not_cross_or_drop_domains():
    document_hash = _api("kingdee_slide.editor.hashes", "document_hash")
    snapshot_hash = _api("kingdee_slide.editor.hashes", "static_snapshot_hash")
    integrity_hash = _api("kingdee_slide.editor.hashes", "integrity_hash")
    document = _fixture()
    snapshot = _snapshot()

    doc_a = document_hash(document)
    ext_changed = copy.deepcopy(document)
    ext_changed["extensions"] = {"com.example.audit": {"v": 1}}
    assert document_hash(ext_changed) != doc_a

    provenance_changed = copy.deepcopy(document)
    provenance_changed["provenance"]["generatedAt"] = "2099-01-01T00:00:00Z"
    assert document_hash(provenance_changed) == doc_a

    snapshot_a = snapshot_hash(snapshot)
    reordered = copy.deepcopy(snapshot)
    reordered["slides"][0]["locked"][0]["text"] = "机密"
    assert snapshot_hash(reordered) != snapshot_a

    provenance = document["provenance"]
    base_integrity = integrity_hash(
        document_hash_value=doc_a,
        snapshot_hash_value=snapshot_a,
        editor_state="verified",
        source_trace_status="verified",
        policy_version=1,
        runtime_version="1.0.0",
        brand_contract_digest=document["brandContractDigest"],
        provenance=provenance,
    )
    changed = copy.deepcopy(provenance)
    changed["editCount"] = 1
    assert integrity_hash(
        document_hash_value=doc_a,
        snapshot_hash_value=snapshot_a,
        editor_state="verified",
        source_trace_status="verified",
        policy_version=1,
        runtime_version="1.0.0",
        brand_contract_digest=document["brandContractDigest"],
        provenance=changed,
    ) != base_integrity
