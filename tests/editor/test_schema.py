from __future__ import annotations

import copy
import importlib
import inspect
import json
from pathlib import Path
from typing import Any, get_args, get_type_hints

import pytest

from kingdee_slide.errors import ContractError


FIXTURES = Path(__file__).with_name("fixtures")
TEST_POLICY = FIXTURES / "test-only-policy-v1.json"
TEST_SNAPSHOT = FIXTURES / "test-only-snapshot-contract-v1.json"
HASH = "sha256:" + ("a" * 64)


def _fixture(name: str = "minimal-editor-doc.json") -> dict[str, Any]:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def _api(module_name: str, name: str):
    try:
        module = importlib.import_module(module_name)
    except ModuleNotFoundError:
        module = None
    value = getattr(module, name, None) if module is not None else None
    assert callable(value), f"{name} must exist to enforce the EditorDoc v1 contract"
    return value


def _test_authority() -> tuple[dict[str, Any], dict[str, Any]]:
    return _api(
        "kingdee_slide.editor.policy", "_load_editor_authority"
    )(TEST_POLICY, TEST_SNAPSHOT)


def _validate(value: dict[str, Any]):
    registry, snapshot = _test_authority()
    validate = _api(
        "kingdee_slide.editor.schema", "_validate_editor_doc"
    )
    if len(inspect.signature(validate).parameters) == 2:
        return validate(value, registry)
    return validate(value, registry, snapshot)


def _set_scenario_policy(document: dict[str, Any], scenario: str) -> None:
    registry, _snapshot = _test_authority()
    entry = next(item for item in registry["entries"] if item["scenario"] == scenario)
    document["scenario"] = scenario
    document["policyRef"] = copy.deepcopy(entry["policyRef"])


@pytest.mark.parametrize("name", ["minimal-editor-doc.json", "editor-doc-with-sidecar.json"])
def test_valid_editor_doc_fixtures_round_trip(name: str):
    value = _fixture(name)
    assert _validate(value) == value


@pytest.mark.parametrize(
    ("path", "key", "value"),
    [
        ((), "unknownTopLevel", True),
        (("metadata",), "media_manifest", "legacy.json"),
        (("policyRef",), "permissions", {"allow": "*"}),
        (("provenance",), "unknownAuditField", "x"),
        (("sources", 0), "sourceHash", HASH),
        (("slides", 0), "unknownSlideField", True),
        (("slides", 0, "title"), "html", "<b>unsafe</b>"),
        (("slides", 0, "components", 0), "style", "position:fixed"),
        (("assets", 0), "filesystemPath", "/tmp/video.mp4"),
    ],
)
def test_schema_wrapper_objects_are_closed(path, key: str, value: object):
    document = _fixture(
        "editor-doc-with-sidecar.json" if path and path[0] == "assets" else "minimal-editor-doc.json"
    )
    target: Any = document
    for part in path:
        target = target[part]
    target[key] = value

    with pytest.raises(ContractError, match="additional|unknown|closed"):
        _validate(document)


def test_provenance_requires_every_v1_field_and_explicit_nulls():
    document = _fixture()
    del document["provenance"]["editedAt"]

    with pytest.raises(ContractError, match="editedAt|required"):
        _validate(document)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("format", "other"),
        ("schemaVersion", 2),
        ("revision", -1),
        ("revision", True),
        ("policyVersion", 0),
        ("policyVersion", True),
        ("documentHash", "a" * 64),
    ],
)
def test_top_level_scalar_contract_is_fail_closed(field: str, value: object):
    document = _fixture()
    document[field] = value

    with pytest.raises(ContractError):
        _validate(document)


def test_metadata_year_is_only_allowed_for_meeting_report():
    document = _fixture()
    document["metadata"]["year"] = 2026
    with pytest.raises(ContractError, match="year|meeting-report"):
        _validate(document)

    _set_scenario_policy(document, "meeting-report")
    assert _validate(document)["metadata"]["year"] == 2026


@pytest.mark.parametrize("year", [True, 1899, 2100, 2026.0])
def test_metadata_year_rejects_bool_and_out_of_range_values(year: object):
    document = _fixture()
    _set_scenario_policy(document, "meeting-report")
    document["metadata"]["year"] = year
    with pytest.raises(ContractError, match="year"):
        _validate(document)


def test_source_contract_uses_frozen_transform_and_string_qualifiers():
    document = _fixture()
    document["sources"][0]["transform"] = "copied"
    with pytest.raises(ContractError, match="transform"):
        _validate(document)

    document = _fixture()
    document["sources"][0]["qualifiers"] = {"scope": "H1"}
    with pytest.raises(ContractError, match="qualifiers"):
        _validate(document)


@pytest.mark.parametrize(
    ("mutator", "message"),
    [
        (lambda doc: doc.__setitem__("documentId", "Not Valid"), "identity"),
        (lambda doc: doc["slides"][0].__setitem__("id", "slide/performance"), "identity"),
        (
            lambda doc: doc["slides"][0].__setitem__("semanticKey", "Performance Summary"),
            "identity",
        ),
        (
            lambda doc: doc["slides"][0]["components"][0].__setitem__(
                "binding", "not/a/binding"
            ),
            "binding",
        ),
        (
            lambda doc: doc["slides"][0]["components"][1].__setitem__(
                "id", "component-kpis"
            ),
            "duplicate identity",
        ),
        (
            lambda doc: doc["slides"][0]["components"][1].update(
                {
                    "id": "slide-performance.title",
                    "binding": "slide-performance.title",
                }
            ),
            "duplicate binding",
        ),
        (
            lambda doc: doc["slides"][0]["components"][0].__setitem__(
                "id", "slide-performance"
            ),
            "duplicate identity",
        ),
    ],
)
def test_identity_and_binding_invariants(mutator, message: str):
    document = _fixture()
    mutator(document)
    with pytest.raises(ContractError, match=message):
        _validate(document)


def test_binding_must_be_structurally_related_to_its_owner_id():
    document = _fixture()
    document["slides"][0]["title"]["binding"] = "other-slide.title"
    with pytest.raises(ContractError, match="binding"):
        _validate(document)

    document = _fixture()
    document["slides"][0]["components"][0]["binding"] = "other-component"
    with pytest.raises(ContractError, match="binding"):
        _validate(document)


def test_component_object_array_items_require_stable_identity():
    document = _fixture()
    del document["slides"][0]["components"][0]["data"]["items"][0]["id"]
    with pytest.raises(ContractError, match="missing identity"):
        _validate(document)


@pytest.mark.parametrize("source_refs", [["unknown-source"], ["source-quarterly-review"] * 2])
def test_source_refs_must_resolve_and_be_unique(source_refs: list[str]):
    document = _fixture()
    document["slides"][0]["sourceRefs"] = source_refs
    with pytest.raises(ContractError, match="source"):
        _validate(document)


def test_schema_rejects_source_records_not_referenced_by_any_owner():
    document = _fixture()
    document["slides"][0]["sourceRefs"] = []

    with pytest.raises(ContractError, match="unreferenced|source"):
        _validate(document)


def test_schema_rejects_component_source_refs_without_registered_leaf():
    document = _fixture()
    document["slides"][0]["components"][0]["data"] = {"nested": {"value": 18}}
    document["slides"][0]["components"][0]["sourceRefs"] = [
        "source-quarterly-review"
    ]

    with pytest.raises(ContractError, match="leaf|source"):
        _validate(document)


@pytest.mark.parametrize(
    ("component_type", "policy_ref"),
    [
        ("unknown-widget", "unknown-widget-v1"),
        ("simple-table", "simple-table-data-v1"),
        ("metrics", "unknown-policy"),
    ],
)
def test_unknown_or_not_yet_structured_component_contract_is_rejected(
    component_type: str, policy_ref: str
):
    document = _fixture()
    component = document["slides"][0]["components"][0]
    component["type"] = component_type
    component["policyRef"] = policy_ref
    with pytest.raises(ContractError, match="component|policy|simple-table"):
        _validate(document)


@pytest.mark.parametrize("forbidden_key", ["__proto__", "prototype", "constructor", "script", "html", "onload"])
def test_component_data_rejects_executable_and_prototype_like_keys(forbidden_key: str):
    document = _fixture()
    document["slides"][0]["components"][0]["data"]["nested"] = {
        forbidden_key: "unsafe"
    }
    with pytest.raises(ContractError, match="forbidden|prototype|executable"):
        _validate(document)


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_component_data_rejects_non_finite_numbers(value: float):
    document = _fixture()
    document["slides"][0]["components"][0]["data"]["items"][0]["value"] = value
    with pytest.raises(ContractError, match="finite|number"):
        _validate(document)


def test_asset_record_references_are_closed_unique_and_resolved():
    document = _fixture("editor-doc-with-sidecar.json")
    document["slides"][0]["components"][0]["data"]["assetId"] = "asset-missing"
    with pytest.raises(ContractError, match="asset"):
        _validate(document)

    document = _fixture("editor-doc-with-sidecar.json")
    duplicate = copy.deepcopy(document["assets"][0])
    duplicate["id"] = "asset-other"
    document["assets"].append(duplicate)
    with pytest.raises(ContractError, match="url|manifest|duplicate"):
        _validate(document)


def test_multiple_assets_share_one_manifest_but_mapping_stays_one_to_one():
    document = _fixture("editor-doc-with-sidecar.json")
    second = copy.deepcopy(document["assets"][0])
    second.update(
        {
            "id": "asset-quarterly-poster",
            "kind": "poster",
            "url": "./deck.assets/bundle-001/posters/poster.png",
            "contentHash": "sha256:" + ("b" * 64),
            "sizeBytes": 2048,
        }
    )
    document["assets"].append(second)
    assert len(_validate(document)["assets"]) == 2

    contradictory = copy.deepcopy(document)
    contradictory["assets"][1]["bundleId"] = "bundle-002"
    with pytest.raises(ContractError, match="one-to-one|bundle|manifest"):
        _validate(contradictory)


@pytest.mark.parametrize(
    ("component_type", "component_policy", "asset_kind"),
    [
        ("image", "image-data-v1", "video"),
        ("video", "video-data-v1", "image"),
    ],
)
def test_media_component_asset_reference_must_match_asset_kind(
    component_type: str, component_policy: str, asset_kind: str
):
    document = _fixture("editor-doc-with-sidecar.json")
    component = document["slides"][0]["components"][0]
    component["type"] = component_type
    component["policyRef"] = component_policy
    document["assets"][0]["kind"] = asset_kind

    with pytest.raises(ContractError, match="asset kind|asset.*type"):
        _validate(document)


def test_changed_bindings_are_unique_and_resolve_to_registered_leaf_bindings():
    document = _fixture()
    change = {
        "binding": "component-kpis.items.metric-revenue.value",
        "beforeHash": "sha256:" + ("1" * 64),
        "afterHash": "sha256:" + ("2" * 64),
    }
    document["provenance"]["changedBindings"] = [change]
    document["provenance"]["editCount"] = 1
    assert _validate(document)["provenance"]["changedBindings"] == [change]

    unknown = _fixture()
    unknown["provenance"]["changedBindings"] = [
        {**change, "binding": "component-kpis.items.unknown.value"}
    ]
    with pytest.raises(ContractError, match="changedBindings|unknown binding"):
        _validate(unknown)

    duplicate = _fixture()
    duplicate["provenance"]["changedBindings"] = [change, copy.deepcopy(change)]
    with pytest.raises(ContractError, match="changedBindings|duplicate binding"):
        _validate(duplicate)

    component_root = _fixture()
    component_root["provenance"]["changedBindings"] = [
        {**change, "binding": "component-kpis"}
    ]
    with pytest.raises(ContractError, match="changedBindings|unknown binding|leaf"):
        _validate(component_root)


def test_non_bindable_component_field_segments_stay_locked():
    document = _fixture()
    document["slides"][0]["components"] = [
        {
            "id": "comp",
            "type": "metrics",
            "binding": "comp",
            "policyRef": "metrics-data-v1",
            "data": {"a.b": 1},
            "sourceRefs": [],
        },
    ]
    document["provenance"]["changedBindings"] = [
        {
            "binding": "comp.a.b",
            "beforeHash": "sha256:" + ("1" * 64),
            "afterHash": "sha256:" + ("2" * 64),
        }
    ]

    with pytest.raises(ContractError, match="changedBindings|unknown binding|leaf"):
        _validate(document)


@pytest.mark.parametrize(
    ("fixture_name", "colliding_identity"),
    [
        ("minimal-editor-doc.json", "slide-performance"),
        ("minimal-editor-doc.json", "source-quarterly-review"),
        ("minimal-editor-doc.json", "component-kpis"),
        ("minimal-editor-doc.json", "metric-revenue"),
        ("editor-doc-with-sidecar.json", "asset-quarterly-video"),
    ],
)
def test_semantic_key_participates_in_deck_wide_identity_registry(
    fixture_name: str, colliding_identity: str
):
    document = _fixture(fixture_name)
    document["slides"][0]["semanticKey"] = colliding_identity
    with pytest.raises(ContractError, match="duplicate identity"):
        _validate(document)


def test_provenance_state_uses_non_null_editor_state_domain():
    for invalid in (None, "edited-unvalidated", "arbitrary"):
        document = _fixture()
        document["provenance"]["state"] = invalid
        with pytest.raises(ContractError, match="state"):
            _validate(document)

    document = _fixture()
    document["provenance"]["state"] = "verified-after-edit"
    assert _validate(document)["provenance"]["state"] == "verified-after-edit"


def test_asset_url_uniqueness_uses_pure_lexical_normalization():
    document = _fixture("editor-doc-with-sidecar.json")
    duplicate = copy.deepcopy(document["assets"][0])
    duplicate.update(
        {
            "id": "asset-quarterly-video-copy",
            "url": "sidecar-demo.assets/bundle-001/./video.mp4",
            "manifestRef": "./sidecar-demo.assets/bundle-001/manifest-copy.json",
        }
    )
    document["assets"][0]["url"] = "./sidecar-demo.assets/bundle-001/video.mp4"
    document["assets"].append(duplicate)

    with pytest.raises(ContractError, match="duplicate asset url"):
        _validate(document)


@pytest.mark.parametrize("url", ["http://[", "http://[::1", "//[bad"])
def test_asset_url_lexical_normalization_has_a_stable_failure_boundary(url: str):
    document = _fixture("editor-doc-with-sidecar.json")
    document["assets"][0]["url"] = url

    with pytest.raises(ContractError, match="asset url|URL"):
        _validate(document)


def test_extensions_round_trip_as_versioned_namespaces():
    document = _fixture()
    document["extensions"] = {
        "com.kingdee.example.v1": {"label": "  保留空格  ", "enabled": True}
    }
    assert _validate(document)["extensions"] == document["extensions"]


@pytest.mark.parametrize(
    "extensions",
    [
        {"not-a-namespace": {}},
        {"com.example.valid": {"__proto__": {}}},
        {"com.example.valid": {"e\u0301": 1, "é": 2}},
        {"com.example.valid": object()},
    ],
)
def test_extensions_reject_invalid_namespace_collision_and_non_json(extensions):
    document = _fixture()
    document["extensions"] = extensions
    with pytest.raises(ContractError):
        _validate(document)


def test_extensions_enforce_depth_node_and_canonical_byte_limits():
    document = _fixture()
    nested: dict[str, Any] = {}
    cursor = nested
    for index in range(9):
        child: dict[str, Any] = {}
        cursor[f"level{index}"] = child
        cursor = child
    document["extensions"] = {"com.example.depth": nested}
    with pytest.raises(ContractError, match="depth"):
        _validate(document)

    document = _fixture()
    document["extensions"] = {"com.example.nodes": list(range(1001))}
    with pytest.raises(ContractError, match="node"):
        _validate(document)

    document = _fixture()
    document["extensions"] = {"com.example.bytes": "x" * (64 * 1024)}
    with pytest.raises(ContractError, match="64|size|bytes"):
        _validate(document)


def test_future_contract_types_are_declared_with_closed_outcome_literal():
    module = importlib.import_module("kingdee_slide.editor.types")
    required = {
        "EditorDoc",
        "StaticSnapshot",
        "SourceRecord",
        "AssetRecord",
        "EditorProvenance",
        "EditorPolicy",
        "Binding",
        "PatchOperation",
        "EditPatchEnvelope",
        "ParsedStructuredDocument",
        "SourceReconciliationItem",
        "SourceReconciliationReport",
        "RevalidationResult",
    }
    assert required <= set(vars(module))
    outcome = get_type_hints(module.RevalidationResult)["outcome"]
    assert set(get_args(outcome)) == {
        "verified_after_edit",
        "layout_checked_source_pending",
        "failed",
    }
    assert set(get_args(getattr(module, "EditorState"))) == {
        "verified",
        "validation-required",
        "verified-after-edit",
        "integrity-error",
    }
    assert set(get_args(getattr(module, "SourceTraceStatus"))) == {
        "verified",
        "unverified",
    }
