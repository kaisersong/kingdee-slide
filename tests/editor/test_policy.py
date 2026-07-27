from __future__ import annotations

import copy
import hashlib
import importlib
import inspect
import json
from pathlib import Path
from typing import Any

import pytest

from kingdee_slide.errors import ContractError


FIXTURES = Path(__file__).with_name("fixtures")
EDITOR_DIR = Path(__file__).parents[2] / "kingdee_slide" / "editor"
PRODUCTION_POLICY = EDITOR_DIR / "policy-v1.json"
PRODUCTION_SNAPSHOT = EDITOR_DIR / "editor-snapshot-contract-v1.json"
PRODUCTION_EXPORT_REGISTRY = EDITOR_DIR / "export-eligibility-registry-v1.json"
TEST_BRAND = FIXTURES / "test-only-brand-contract-v1.json"
TEST_POLICY = FIXTURES / "test-only-policy-v1.json"
TEST_SNAPSHOT = FIXTURES / "test-only-snapshot-contract-v1.json"
PROJECTION_FIELDS = (
    "schemaVersion",
    "policyVersion",
    "runtimeVersion",
    "brandProfile",
    "scenario",
)
POLICY_DIGEST_FIELDS = (
    "allowedComponentTypes",
    "allowedPolicyRefs",
    "componentPolicyRefs",
    "permissionLevels",
    "policyRules",
    "slideTextPolicyRefs",
    "snapshotContractDigest",
)
AUTHORITY_FIELDS = (
    "schemaVersion",
    "policyVersion",
    "runtimeVersion",
    "brandProfile",
    "scenario",
    "brandContractDigest",
)
PRODUCTION_COMPONENT_TYPES = (
    "statement",
    "bullet-list",
    "info-cards",
    "metrics",
    "bar-chart",
    "donut-chart",
    "comparison",
    "process",
    "timeline",
    "matrix",
    "quote",
    "image",
    "video",
    "icon-grid",
    "icon-feature-list",
)
PRODUCTION_SLIDE_ROLES = (
    "cover",
    "agenda",
    "section",
    "content",
    "closing",
    "legal",
)
PRODUCTION_TUPLES = (
    ("kingdee-standard-v1", "standard"),
    ("kingdee-standard-v1", "meeting-report"),
    ("group-standard-2024", "standard"),
    ("group-standard-2024", "meeting-report"),
)


def _fixture() -> dict[str, Any]:
    return json.loads((FIXTURES / "minimal-editor-doc.json").read_text(encoding="utf-8"))


def _read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _api(name: str):
    try:
        module = importlib.import_module("kingdee_slide.editor.policy")
    except ModuleNotFoundError:
        module = None
    value = getattr(module, name, None) if module is not None else None
    assert callable(value), f"{name} must exist for runtime-owned policy enforcement"
    return value


def _digest(value: Any) -> str:
    canonical = importlib.import_module(
        "kingdee_slide.editor.hashes"
    ).canonical_json_bytes
    return "sha256:" + hashlib.sha256(canonical(value)).hexdigest()


def _test_authority() -> tuple[dict[str, Any], dict[str, Any]]:
    return _api("_load_editor_authority")(TEST_POLICY, TEST_SNAPSHOT)


def _call_private_resolver(
    document: dict[str, Any],
    registry: dict[str, Any],
    snapshot: dict[str, Any],
) -> dict[str, Any]:
    resolve = _api("_resolve_editor_policy")
    if len(inspect.signature(resolve).parameters) == 2:
        return resolve(document, registry)
    return resolve(document, registry, snapshot)


def _call_private_validator(
    document: dict[str, Any],
    registry: dict[str, Any],
    snapshot: dict[str, Any],
) -> dict[str, Any]:
    module = importlib.import_module("kingdee_slide.editor.schema")
    validate = getattr(module, "_validate_editor_doc", None)
    assert callable(validate), (
        "_validate_editor_doc must exist for explicit test-only authority"
    )
    if len(inspect.signature(validate).parameters) == 2:
        return validate(document, registry)
    return validate(document, registry, snapshot)


def _resolve_test_policy(document: dict[str, Any]) -> dict[str, Any]:
    registry, snapshot = _test_authority()
    return _call_private_resolver(document, registry, snapshot)


def _validate_test_document(document: dict[str, Any]) -> dict[str, Any]:
    registry, snapshot = _test_authority()
    return _call_private_validator(document, registry, snapshot)


def _write_authority(
    tmp_path: Path,
    registry: dict[str, Any],
    snapshot: dict[str, Any],
) -> tuple[Path, Path]:
    policy_path = tmp_path / "policy-v1.json"
    snapshot_path = tmp_path / "editor-snapshot-contract-v1.json"
    policy_path.write_text(
        json.dumps(registry, ensure_ascii=False),
        encoding="utf-8",
    )
    snapshot_path.write_text(
        json.dumps(snapshot, ensure_ascii=False),
        encoding="utf-8",
    )
    return policy_path, snapshot_path


def _load_mutated_authority(
    tmp_path: Path,
    *,
    registry: dict[str, Any] | None = None,
    snapshot: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    policy_path, snapshot_path = _write_authority(
        tmp_path,
        copy.deepcopy(
            _read_json(TEST_POLICY) if registry is None else registry
        ),
        copy.deepcopy(
            _read_json(TEST_SNAPSHOT) if snapshot is None else snapshot
        ),
    )
    return _api("_load_editor_authority")(policy_path, snapshot_path)


def _repin_registry_to_snapshot(
    registry: dict[str, Any],
    snapshot: dict[str, Any],
) -> None:
    snapshot_digest = _digest(snapshot)
    registry["snapshotContractDigest"] = snapshot_digest
    for entry in registry["entries"]:
        entry["snapshotContractDigest"] = snapshot_digest
        policy_domain = {field: entry[field] for field in POLICY_DIGEST_FIELDS}
        entry["policyRef"]["digest"] = _digest(policy_domain)
        entry["entryDigest"] = _digest(
            {
                field: value
                for field, value in entry.items()
                if field != "entryDigest"
            }
        )


def _export_registry_digest(registry: dict[str, Any]) -> str:
    return _digest(
        {
            field: value
            for field, value in registry.items()
            if field != "registryDigest"
        }
    )


def _write_complete_authority(
    tmp_path: Path,
    registry: dict[str, Any],
    snapshot: dict[str, Any],
    export_registry: dict[str, Any],
) -> tuple[Path, Path, Path]:
    policy_path, snapshot_path = _write_authority(tmp_path, registry, snapshot)
    export_path = tmp_path / "export-eligibility-registry-v1.json"
    export_path.write_text(
        json.dumps(export_registry, ensure_ascii=False),
        encoding="utf-8",
    )
    return policy_path, snapshot_path, export_path


def _load_mutated_complete_authority(
    tmp_path: Path,
    *,
    registry: dict[str, Any] | None = None,
    snapshot: dict[str, Any] | None = None,
    export_registry: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    paths = _write_complete_authority(
        tmp_path,
        copy.deepcopy(
            _read_json(PRODUCTION_POLICY) if registry is None else registry
        ),
        copy.deepcopy(
            _read_json(PRODUCTION_SNAPSHOT) if snapshot is None else snapshot
        ),
        copy.deepcopy(
            _read_json(PRODUCTION_EXPORT_REGISTRY)
            if export_registry is None
            else export_registry
        ),
    )
    return _api("_load_complete_editor_authority")(*paths)


def _repin_complete_authority(
    registry: dict[str, Any],
    snapshot: dict[str, Any],
    export_registry: dict[str, Any],
    *,
    sync_export_authorities: bool = True,
) -> None:
    _repin_registry_to_snapshot(registry, snapshot)
    export_registry["snapshotContractDigest"] = registry["snapshotContractDigest"]
    if sync_export_authorities:
        export_registry["authorities"] = [
            {
                field: copy.deepcopy(entry[field])
                for field in AUTHORITY_FIELDS
            }
            | {"policyRef": copy.deepcopy(entry["policyRef"])}
            for entry in registry["entries"]
        ]
    export_registry["registryDigest"] = _export_registry_digest(export_registry)


def _production_document(
    entry: dict[str, Any],
) -> dict[str, Any]:
    document = _fixture()
    for field in (
        "schemaVersion",
        "policyVersion",
        "runtimeVersion",
        "brandProfile",
        "brandContractDigest",
        "scenario",
    ):
        document[field] = copy.deepcopy(entry[field])
    document["policyRef"] = copy.deepcopy(entry["policyRef"])
    if entry["scenario"] == "meeting-report":
        document["metadata"]["year"] = 2026
    from kingdee_slide.editor.hashes import document_hash

    document["documentHash"] = document_hash(document)
    document["provenance"]["lastVerifiedDocumentHash"] = document["documentHash"]
    return document


def test_test_only_registry_exactly_resolves_the_frozen_document_tuple():
    policy = _resolve_test_policy(_fixture())
    assert policy["schemaVersion"] == 1
    assert policy["policyVersion"] == 1
    assert policy["runtimeVersion"] == "0.0.0-test"
    assert policy["brandProfile"] == "test-only-brand-v1"
    assert policy["scenario"] == "standard"
    assert "simple-table" not in policy["allowedComponentTypes"]
    assert {"content-title", "metrics-data-v1", "bar-chart-data-v1"} <= set(
        policy["allowedPolicyRefs"]
    )


@pytest.mark.parametrize("value", [None, [], "x", 3])
def test_policy_resolution_rejects_non_object_roots_with_stable_error(value: object):
    with pytest.raises(ContractError, match="integrity-error.*object"):
        _api("resolve_editor_policy")(value)


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("schemaVersion",), True),
        (("schemaVersion",), 2),
        (("policyVersion",), True),
        (("policyVersion",), 2),
        (("runtimeVersion",), "9.9.9"),
        (("brandProfile",), "unknown-brand"),
        (("brandContractDigest",), "sha256:" + ("1" * 64)),
        (("scenario",), "unknown-scenario"),
        (("policyRef", "id"), "unknown-policy"),
        (("policyRef", "digest"), "sha256:" + ("2" * 64)),
    ],
)
def test_unknown_or_mismatched_policy_tuple_fails_closed_with_stable_code(path, value):
    document = _fixture()
    target: Any = document
    for part in path[:-1]:
        target = target[part]
    target[path[-1]] = value

    with pytest.raises(ContractError, match="integrity-error"):
        _resolve_test_policy(document)


def test_document_self_report_cannot_expand_runtime_permissions():
    document = _fixture()
    document["extensions"] = {
        "com.example.policy": {
            "allowedComponentTypes": ["script", "simple-table"],
            "allowedPolicyRefs": ["allow-all"],
        }
    }
    policy = _resolve_test_policy(document)
    assert "script" not in policy["allowedComponentTypes"]
    assert "simple-table" not in policy["allowedComponentTypes"]
    assert "allow-all" not in policy["allowedPolicyRefs"]


def test_private_policy_resolution_revalidates_mutated_registry_digests():
    registry, snapshot = _test_authority()
    registry["entries"][0]["policyRules"]["statement-data-v1"]["level"] = "locked"

    with pytest.raises(ContractError, match="digest|integrity-error"):
        _call_private_resolver(_fixture(), registry, snapshot)


def test_private_document_validation_revalidates_mutated_registry_digests():
    registry, snapshot = _test_authority()
    registry["entries"][0]["componentPolicyRefs"][
        "metrics"
    ] = "statement-data-v1"
    document = _fixture()
    document["slides"][0]["components"][0]["policyRef"] = "statement-data-v1"

    with pytest.raises(ContractError, match="digest|integrity-error"):
        _call_private_validator(document, registry, snapshot)


@pytest.mark.parametrize("caller", ["resolver", "validator"])
def test_private_use_rejects_self_consistent_registry_only_projection_drift(
    caller: str,
):
    registry, snapshot = _test_authority()
    entry = registry["entries"][0]
    entry["policyVersion"] = 2
    _repin_registry_to_snapshot(registry, snapshot)
    document = _fixture()
    document["policyVersion"] = 2
    document["policyRef"] = copy.deepcopy(entry["policyRef"])

    with pytest.raises(
        ContractError,
        match="combination|projection|exact|mismatch|integrity-error",
    ):
        if caller == "resolver":
            _call_private_resolver(document, registry, snapshot)
        else:
            _call_private_validator(document, registry, snapshot)


@pytest.mark.parametrize("caller", ["resolver", "validator"])
def test_private_use_rejects_self_consistent_snapshot_only_projection_drift(
    caller: str,
):
    registry, snapshot = _test_authority()
    snapshot["supportedCombinations"][0]["policyVersion"] = 2
    _repin_registry_to_snapshot(registry, snapshot)
    document = _fixture()
    document["policyRef"] = copy.deepcopy(registry["entries"][0]["policyRef"])

    with pytest.raises(
        ContractError,
        match="combination|projection|exact|mismatch|integrity-error",
    ):
        if caller == "resolver":
            _call_private_resolver(document, registry, snapshot)
        else:
            _call_private_validator(document, registry, snapshot)


def test_registered_policy_ref_must_match_component_type_and_slide_role():
    document = _fixture()
    document["slides"][0]["components"][0]["policyRef"] = "video-data-v1"
    with pytest.raises(ContractError, match="policy ref|policyRef"):
        _validate_test_document(document)

    document = _fixture()
    document["slides"][0]["title"]["policyRef"] = "cover-title"
    with pytest.raises(ContractError, match="policy ref|policyRef"):
        _validate_test_document(document)


def test_standard_and_meeting_closing_permissions_are_scenario_specific():
    registry, _snapshot = _test_authority()
    standard = next(item for item in registry["entries"] if item["scenario"] == "standard")
    meeting = next(
        item for item in registry["entries"] if item["scenario"] == "meeting-report"
    )

    for field in ("title", "subtitle"):
        standard_ref = standard["slideTextPolicyRefs"]["closing"][field]
        meeting_ref = meeting["slideTextPolicyRefs"]["closing"][field]
        assert standard["policyRules"][standard_ref]["level"] == "locked"
        assert meeting["policyRules"][meeting_ref]["level"] == "constrained"
    assert standard["policyRef"]["digest"] != meeting["policyRef"]["digest"]


def test_test_only_policy_and_snapshot_are_loaded_as_versioned_closed_data():
    registry, snapshot = _test_authority()

    assert registry["registryVersion"] == 1
    assert len(registry["entries"]) == 2
    assert snapshot["contractVersion"] == 1
    assert snapshot["canonicalization"]["algorithm"] == "RFC8785-JCS"
    assert snapshot["canonicalization"]["numberSerialization"] == "ECMAScript-Number"
    assert "data-kd-binding" in snapshot["dataKdAttributes"]
    assert "script#kingdee-doc" in snapshot["reservedSelectors"]
    assert "kingdee-doc" in snapshot["reservedIds"]
    assert len(snapshot["supportedCombinations"]) == 2


def test_custom_registry_and_snapshot_loader_reject_unknown_fields(tmp_path: Path):
    registry = _read_json(TEST_POLICY)
    registry["unexpected"] = True
    with pytest.raises(ContractError, match="additional|unknown|closed"):
        _load_mutated_authority(tmp_path, registry=registry)

    snapshot = _read_json(TEST_SNAPSHOT)
    snapshot["unexpected"] = True
    with pytest.raises(ContractError, match="additional|unknown|closed"):
        _load_mutated_authority(tmp_path, snapshot=snapshot)


def test_versioned_registry_rejects_integral_float_version(tmp_path: Path):
    registry = _read_json(TEST_POLICY)
    registry["registryVersion"] = 1.0

    with pytest.raises(ContractError, match="registryVersion|integer"):
        _load_mutated_authority(tmp_path, registry=registry)


def test_policy_rule_level_rejects_non_text_after_all_digests_are_recomputed(
    tmp_path: Path,
):
    registry = _read_json(TEST_POLICY)
    snapshot = _read_json(TEST_SNAPSHOT)
    registry["entries"][0]["policyRules"]["statement-data-v1"]["level"] = []
    _repin_registry_to_snapshot(registry, snapshot)

    with pytest.raises(ContractError, match="level|permission|text"):
        _load_mutated_authority(
            tmp_path,
            registry=registry,
            snapshot=snapshot,
        )


def test_permission_levels_are_the_closed_v1_domain_after_digest_recompute(
    tmp_path: Path,
):
    registry = _read_json(TEST_POLICY)
    snapshot = _read_json(TEST_SNAPSHOT)
    entry = registry["entries"][0]
    entry["permissionLevels"].append("allow-all")
    entry["policyRules"]["statement-data-v1"]["level"] = "allow-all"
    _repin_registry_to_snapshot(registry, snapshot)

    with pytest.raises(
        ContractError,
        match="permissionLevels|permission.*domain|allow-all|v1",
    ):
        _load_mutated_authority(
            tmp_path,
            registry=registry,
            snapshot=snapshot,
        )


@pytest.mark.parametrize(
    ("mutator", "message"),
    [
        (
            lambda value: value["canonicalization"].__setitem__("version", True),
            "canonicalization.version|integer",
        ),
        (
            lambda value: value.__setitem__("canonicalization", []),
            "canonicalization|object",
        ),
        (
            lambda value: value["supportedCombinations"][0].__setitem__(
                "schemaVersion", True
            ),
            "schemaVersion|positive integer",
        ),
        (
            lambda value: value["supportedCombinations"][0].__setitem__(
                "policyVersion", True
            ),
            "policyVersion|positive integer",
        ),
        (
            lambda value: value["supportedCombinations"][0].__setitem__(
                "runtimeVersion", []
            ),
            "runtimeVersion|non-empty text",
        ),
        (
            lambda value: value["goldenVectors"][0].__setitem__("name", []),
            "goldenVectors.*name|non-empty text",
        ),
        (
            lambda value: value["goldenVectors"][0].__setitem__("canonical", True),
            "goldenVectors.*canonical|non-empty text",
        ),
        (
            lambda value: value["goldenVectors"][0].__setitem__("sha256", True),
            "goldenVectors.*sha256|lowercase hexadecimal",
        ),
        (
            lambda value: value.__setitem__("snapshotSchema", {}),
            "snapshotSchema|schema",
        ),
    ],
)
def test_snapshot_authority_data_rejects_malformed_types_and_empty_schema(
    tmp_path: Path, mutator, message: str
):
    registry = _read_json(TEST_POLICY)
    snapshot = _read_json(TEST_SNAPSHOT)
    mutator(snapshot)
    _repin_registry_to_snapshot(registry, snapshot)

    with pytest.raises(ContractError, match=message):
        _load_mutated_authority(
            tmp_path,
            registry=registry,
            snapshot=snapshot,
        )


@pytest.mark.parametrize(
    "mutation",
    [
        "array-root",
        "open-object-without-required",
        "additional-properties-enabled",
    ],
)
def test_snapshot_schema_semantics_reject_fully_repinned_open_or_wrong_root(
    tmp_path: Path,
    mutation: str,
):
    registry = _read_json(TEST_POLICY)
    snapshot = _read_json(TEST_SNAPSHOT)
    if mutation == "array-root":
        snapshot["snapshotSchema"] = {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "type": "array",
            "items": {},
        }
    elif mutation == "open-object-without-required":
        snapshot["snapshotSchema"] = {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "type": "object",
            "properties": {
                "contractVersion": {"const": 1},
                "slides": {"type": "array"},
            },
        }
    else:
        snapshot["snapshotSchema"]["additionalProperties"] = True

    _repin_registry_to_snapshot(registry, snapshot)
    mutated_snapshot_digest = _digest(snapshot)
    assert registry["snapshotContractDigest"] == mutated_snapshot_digest
    for entry in registry["entries"]:
        assert entry["snapshotContractDigest"] == mutated_snapshot_digest
        assert entry["policyRef"]["digest"] == _digest(
            {field: entry[field] for field in POLICY_DIGEST_FIELDS}
        )
        assert entry["entryDigest"] == _digest(
            {
                field: value
                for field, value in entry.items()
                if field != "entryDigest"
            }
        )

    with pytest.raises(
        ContractError,
        match="snapshotSchema|schema|object|required|closed|additional",
    ):
        _load_mutated_authority(
            tmp_path,
            registry=registry,
            snapshot=snapshot,
        )


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("attributeAllowlist", "onclick"),
        ("reservedSelectors", "script.evil"),
        ("reservedIds", "evil"),
        ("dataKdAttributes", "data-kd-evil"),
    ],
)
def test_snapshot_authority_registries_are_pinned_by_runtime_policy(
    tmp_path: Path, field: str, value: str
):
    snapshot = _read_json(TEST_SNAPSHOT)
    snapshot[field].append(value)

    with pytest.raises(ContractError, match="digest|integrity-error|pinned"):
        _load_mutated_authority(tmp_path, snapshot=snapshot)


def test_policy_ref_digest_binds_the_snapshot_contract_authority(tmp_path: Path):
    registry = _read_json(TEST_POLICY)
    entry = registry["entries"][0]
    entry["snapshotContractDigest"] = "sha256:" + ("1" * 64)
    entry["entryDigest"] = _digest(
        {key: value for key, value in entry.items() if key != "entryDigest"}
    )

    with pytest.raises(
        ContractError,
        match="digest|pinned|integrity-error",
    ):
        _load_mutated_authority(tmp_path, registry=registry)


def test_entry_snapshot_pin_cannot_diverge_from_registry_and_actual_snapshot(
    tmp_path: Path,
):
    registry = _read_json(TEST_POLICY)
    entry = registry["entries"][0]
    entry["snapshotContractDigest"] = "sha256:" + ("1" * 64)
    policy_domain = {field: entry[field] for field in POLICY_DIGEST_FIELDS}
    entry["policyRef"]["digest"] = _digest(policy_domain)
    entry["entryDigest"] = _digest(
        {key: value for key, value in entry.items() if key != "entryDigest"}
    )

    with pytest.raises(
        ContractError,
        match="snapshot.*digest|digest.*snapshot|pinned|integrity-error",
    ):
        _load_mutated_authority(tmp_path, registry=registry)


def test_policy_registry_is_not_a_decorative_json_file(tmp_path: Path):
    registry = _read_json(TEST_POLICY)
    registry["entries"][0]["policyRules"]["statement-data-v1"]["level"] = "locked"

    with pytest.raises(ContractError, match="digest|integrity-error"):
        _load_mutated_authority(tmp_path, registry=registry)


def test_task3b_production_authorities_are_nonempty_and_exactly_projected():
    registry = _read_json(PRODUCTION_POLICY)
    snapshot = _read_json(PRODUCTION_SNAPSHOT)
    assert PRODUCTION_EXPORT_REGISTRY.exists()
    export_registry = _read_json(PRODUCTION_EXPORT_REGISTRY)

    expected_five = [
        (1, 1, "1.0.0", brand_profile, scenario)
        for brand_profile, scenario in PRODUCTION_TUPLES
    ]
    policy_five = [
        tuple(entry[field] for field in PROJECTION_FIELDS)
        for entry in registry["entries"]
    ]
    snapshot_five = [
        tuple(combination[field] for field in PROJECTION_FIELDS)
        for combination in snapshot["supportedCombinations"]
    ]
    export_five = [
        tuple(authority[field] for field in PROJECTION_FIELDS)
        for authority in export_registry["authorities"]
    ]
    assert policy_five == expected_five
    assert snapshot_five == expected_five
    assert export_five == expected_five
    assert len(set(policy_five)) == len(expected_five)
    assert len(set(snapshot_five)) == len(expected_five)
    assert len(set(export_five)) == len(expected_five)

    policy_full = [
        tuple(entry[field] for field in AUTHORITY_FIELDS)
        + (entry["policyRef"]["id"], entry["policyRef"]["digest"])
        for entry in registry["entries"]
    ]
    export_full = [
        tuple(authority[field] for field in AUTHORITY_FIELDS)
        + (authority["policyRef"]["id"], authority["policyRef"]["digest"])
        for authority in export_registry["authorities"]
    ]
    assert export_full == policy_full
    assert export_registry["registryDigest"] == _export_registry_digest(
        export_registry
    )


def test_task3b_production_registry_top_level_pins_the_whole_snapshot_contract():
    registry = _read_json(PRODUCTION_POLICY)
    snapshot = _read_json(PRODUCTION_SNAPSHOT)
    export_registry = _read_json(PRODUCTION_EXPORT_REGISTRY)
    assert "snapshotContractDigest" in registry, (
        "policy registry must carry the top-level snapshot authority pin"
    )
    assert registry["snapshotContractDigest"] == _digest(snapshot)
    assert export_registry["snapshotContractDigest"] == _digest(snapshot)


def test_task3b_production_authority_contains_no_placeholder_or_test_tuple():
    authority_text = "\n".join(
        path.read_text(encoding="utf-8")
        for path in sorted(EDITOR_DIR.rglob("*"))
        if path.is_file()
        and path.suffix in {".py", ".json"}
        and "__pycache__" not in path.parts
    )
    assert "dddddddddddddddd" not in authority_text
    assert "0000000000000000" not in authority_text
    assert "0.0.0-test" not in authority_text
    assert "test-only-brand-v1" not in authority_text
    assert "test-only-editor-policy-v1" not in authority_text


def test_public_production_loaders_successfully_load_complete_authority():
    registry = _api("load_editor_policy_registry")()
    snapshot = _api("load_snapshot_contract")()
    export_registry = _api("load_export_eligibility_registry")()

    assert registry["registryVersion"] == 1
    assert len(registry["entries"]) == 4
    assert registry["snapshotContractDigest"] == _digest(snapshot)
    assert snapshot["contractVersion"] == 1
    assert len(snapshot["supportedCombinations"]) == 4
    assert snapshot["goldenVectors"]
    assert export_registry["registryVersion"] == 1
    assert len(export_registry["authorities"]) == 4
    assert export_registry["registryDigest"] == _export_registry_digest(
        export_registry
    )


def test_production_policy_payload_is_the_exact_approved_v1_contract():
    registry = _api("load_editor_policy_registry")()
    expected_slide_refs = [
        item
        for role in PRODUCTION_SLIDE_ROLES
        for item in (f"{role}-title", f"{role}-subtitle")
    ]
    expected_component_refs = [
        f"{component_type}-data-v1"
        for component_type in PRODUCTION_COMPONENT_TYPES
    ]
    expected_component_levels = {
        **{
            f"{component_type}-data-v1": "constrained"
            for component_type in ("statement", "bullet-list", "info-cards")
        },
        **{
            f"{component_type}-data-v1": "data-only"
            for component_type in ("metrics", "bar-chart", "donut-chart")
        },
        **{
            f"{component_type}-data-v1": "agent-only"
            for component_type in PRODUCTION_COMPONENT_TYPES[6:]
        },
    }
    for entry in registry["entries"]:
        assert entry["permissionLevels"] == [
            "locked",
            "constrained",
            "data-only",
            "agent-only",
        ]
        assert entry["allowedComponentTypes"] == list(PRODUCTION_COMPONENT_TYPES)
        assert entry["allowedPolicyRefs"] == (
            expected_slide_refs + expected_component_refs
        )
        assert entry["componentPolicyRefs"] == {
            component_type: f"{component_type}-data-v1"
            for component_type in PRODUCTION_COMPONENT_TYPES
        }
        assert entry["slideTextPolicyRefs"] == {
            role: {
                "title": f"{role}-title",
                "subtitle": f"{role}-subtitle",
            }
            for role in PRODUCTION_SLIDE_ROLES
        }
        assert {
            policy_ref: rule["level"]
            for policy_ref, rule in entry["policyRules"].items()
            if policy_ref in expected_component_levels
        } == expected_component_levels
        expected_slide_levels = {
            "cover": "constrained",
            "agenda": "locked",
            "section": "constrained",
            "content": "constrained",
            "closing": (
                "locked"
                if entry["scenario"] == "standard"
                else "constrained"
            ),
            "legal": "locked",
        }
        for role, level in expected_slide_levels.items():
            assert entry["policyRules"][f"{role}-title"]["level"] == level
            assert entry["policyRules"][f"{role}-subtitle"]["level"] == level


def test_production_brand_digests_are_fresh_task2_authority():
    from kingdee_slide.brand.contract import brand_contract_digest

    registry = _api("load_editor_policy_registry")()
    for entry in registry["entries"]:
        assert entry["brandContractDigest"] == brand_contract_digest(
            entry["brandProfile"]
        )


@pytest.mark.parametrize(
    "entry_index",
    range(4),
)
def test_public_resolver_and_validator_accept_each_real_production_tuple(
    entry_index: int,
):
    registry = _api("load_editor_policy_registry")()
    document = _production_document(registry["entries"][entry_index])
    resolved = _api("resolve_editor_policy")(document)
    assert resolved == registry["entries"][entry_index]
    assert (
        importlib.import_module("kingdee_slide.editor.schema").validate_editor_doc(
            document
        )
        == document
    )


@pytest.mark.parametrize(
    ("field_path", "value"),
    [
        (("schemaVersion",), 2),
        (("policyVersion",), 2),
        (("runtimeVersion",), "9.9.9"),
        (("brandProfile",), "unknown-brand"),
        (("scenario",), "unknown-scenario"),
        (("brandContractDigest",), "sha256:" + ("1" * 64)),
        (("policyRef", "id"), "unknown-policy"),
        (("policyRef", "digest"), "sha256:" + ("2" * 64)),
    ],
)
def test_public_production_tuple_rejects_every_dimension_mismatch(
    field_path: tuple[str, ...],
    value: Any,
):
    registry = _read_json(PRODUCTION_POLICY)
    document = _production_document(registry["entries"][0])
    target: Any = document
    for part in field_path[:-1]:
        target = target[part]
    target[field_path[-1]] = value
    from kingdee_slide.editor.hashes import document_hash

    document["documentHash"] = document_hash(document)
    document["provenance"]["lastVerifiedDocumentHash"] = document["documentHash"]

    with pytest.raises(ContractError, match="integrity-error"):
        _api("resolve_editor_policy")(document)


def test_public_authority_api_signatures_expose_no_override_seam():
    policy_module = importlib.import_module("kingdee_slide.editor.policy")
    schema_module = importlib.import_module("kingdee_slide.editor.schema")
    expected = {
        policy_module.load_editor_policy_registry: [],
        policy_module.load_snapshot_contract: [],
        policy_module.load_export_eligibility_registry: [],
        policy_module.resolve_editor_policy: ["doc"],
        schema_module.validate_editor_doc: ["value"],
    }
    for function, parameters in expected.items():
        assert list(inspect.signature(function).parameters) == parameters

    with pytest.raises(TypeError):
        policy_module.load_editor_policy_registry(TEST_POLICY)
    with pytest.raises(TypeError):
        policy_module.load_snapshot_contract(TEST_SNAPSHOT)
    with pytest.raises(TypeError):
        policy_module.load_export_eligibility_registry(PRODUCTION_EXPORT_REGISTRY)


def test_private_authority_cores_require_the_complete_registry_snapshot_pair():
    policy_module = importlib.import_module("kingdee_slide.editor.policy")
    schema_module = importlib.import_module("kingdee_slide.editor.schema")

    for function in (
        policy_module._resolve_editor_policy,
        schema_module._validate_editor_doc,
    ):
        parameters = list(inspect.signature(function).parameters)
        assert len(parameters) == 3
        assert parameters[-1] == "snapshot_contract"


def test_private_authority_seams_are_not_exported():
    package = importlib.import_module("kingdee_slide.editor")
    policy_module = importlib.import_module("kingdee_slide.editor.policy")
    schema_module = importlib.import_module("kingdee_slide.editor.schema")

    expected_exports = {
        package: {
            "canonical_json_bytes",
            "document_hash",
            "integrity_hash",
            "resolve_editor_policy",
            "serialize_editor_doc_script_data",
            "source_binding_map",
            "static_snapshot_hash",
            "validate_editor_doc",
        },
        policy_module: {
            "load_export_eligibility_registry",
            "load_editor_policy_registry",
            "load_snapshot_contract",
            "resolve_editor_policy",
            "validate_static_snapshot",
        },
        schema_module: {"validate_editor_doc"},
    }
    for module, expected in expected_exports.items():
        exports = module.__all__
        assert set(exports) == expected
        assert all(not exported.startswith("_") for exported in exports)
        assert all("test-only" not in exported for exported in exports)


def test_test_only_authority_digests_recompute_from_explicit_canonical_inputs():
    strict_decode = importlib.import_module(
        "kingdee_slide.editor.schema"
    )._decode_editor_doc_json
    brand = strict_decode(TEST_BRAND.read_bytes())
    registry = _read_json(TEST_POLICY)
    snapshot = _read_json(TEST_SNAPSHOT)
    brand_digest = _digest(brand)
    snapshot_digest = _digest(snapshot)

    assert set(brand) == {
        "schemaVersion",
        "canonicalization",
        "brandProfile",
        "brandContract",
        "normativePageRules",
        "mediaRules",
        "brandAssetManifest",
    }
    assert brand["schemaVersion"] == 1
    assert brand["brandProfile"] == "test-only-brand-v1"
    assert registry["snapshotContractDigest"] == snapshot_digest

    for entry in registry["entries"]:
        assert entry["runtimeVersion"] == "0.0.0-test"
        assert entry["brandProfile"] == "test-only-brand-v1"
        assert entry["brandContractDigest"] == brand_digest
        assert entry["snapshotContractDigest"] == snapshot_digest
        assert entry["policyRef"]["id"] == "test-only-editor-policy-v1"
        policy_domain = {field: entry[field] for field in POLICY_DIGEST_FIELDS}
        assert entry["policyRef"]["digest"] == _digest(policy_domain)
        entry_domain = {
            field: value
            for field, value in entry.items()
            if field != "entryDigest"
        }
        assert entry["entryDigest"] == _digest(entry_domain)

    for vector in snapshot["goldenVectors"]:
        canonical = importlib.import_module(
            "kingdee_slide.editor.hashes"
        ).canonical_json_bytes(vector["snapshot"])
        assert vector["canonical"] == canonical.decode("utf-8")
        assert vector["sha256"] == hashlib.sha256(canonical).hexdigest()

    fixture_text = (
        TEST_BRAND.read_text(encoding="utf-8")
        + TEST_POLICY.read_text(encoding="utf-8")
        + TEST_SNAPSHOT.read_text(encoding="utf-8")
    )
    assert "dddddddddddddddd" not in fixture_text
    assert "0000000000000000" not in fixture_text


def test_test_only_authority_has_unique_exact_five_dimensional_projections():
    registry = _read_json(TEST_POLICY)
    snapshot = _read_json(TEST_SNAPSHOT)
    policy_projections = [
        tuple(entry[field] for field in PROJECTION_FIELDS)
        for entry in registry["entries"]
    ]
    snapshot_projections = [
        tuple(combination[field] for field in PROJECTION_FIELDS)
        for combination in snapshot["supportedCombinations"]
    ]

    assert len(policy_projections) == len(set(policy_projections))
    assert len(snapshot_projections) == len(set(snapshot_projections))
    assert set(policy_projections) == set(snapshot_projections)


def test_same_test_document_private_passes_and_public_fails_closed():
    document = _fixture()
    with pytest.raises(ContractError, match="integrity-error"):
        _api("resolve_editor_policy")(document)
    with pytest.raises(ContractError, match="integrity-error"):
        importlib.import_module(
            "kingdee_slide.editor.schema"
        ).validate_editor_doc(document)

    resolved = _resolve_test_policy(document)
    assert resolved["scenario"] == document["scenario"]
    assert _validate_test_document(document) == document


def test_explicit_test_authority_does_not_mutate_public_production_authority():
    load_registry = _api("load_editor_policy_registry")
    load_snapshot = _api("load_snapshot_contract")
    production_before = (load_registry(), load_snapshot())

    registry, snapshot = _test_authority()
    assert registry["entries"]
    assert snapshot["supportedCombinations"]
    assert (load_registry(), load_snapshot()) == production_before


def test_cwd_environment_and_fixture_placement_cannot_activate_test_authority(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    load_registry = _api("load_editor_policy_registry")
    load_snapshot = _api("load_snapshot_contract")
    load_export_registry = _api("load_export_eligibility_registry")
    baseline = (load_registry(), load_snapshot(), load_export_registry())

    (tmp_path / "policy-v1.json").write_text(
        TEST_POLICY.read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    (tmp_path / "editor-snapshot-contract-v1.json").write_text(
        TEST_SNAPSHOT.read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    (tmp_path / "export-eligibility-registry-v1.json").write_text(
        json.dumps(
            {
                "registryVersion": 1,
                "snapshotContractDigest": "sha256:" + ("1" * 64),
                "authorities": [],
                "registryDigest": "sha256:" + ("2" * 64),
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("KINGDEE_SLIDE_POLICY_PATH", str(TEST_POLICY))
    monkeypatch.setenv("KINGDEE_SLIDE_EDITOR_POLICY_PATH", str(TEST_POLICY))
    monkeypatch.setenv("KINGDEE_SLIDE_SNAPSHOT_PATH", str(TEST_SNAPSHOT))
    monkeypatch.setenv(
        "KINGDEE_SLIDE_EXPORT_ELIGIBILITY_PATH",
        str(tmp_path / "export-eligibility-registry-v1.json"),
    )
    monkeypatch.setenv("KINGDEE_SLIDE_EDITOR_AUTHORITY_DIR", str(FIXTURES))

    assert (load_registry(), load_snapshot(), load_export_registry()) == baseline
    assert len(baseline[0]["entries"]) == 4
    assert len(baseline[1]["supportedCombinations"]) == 4
    assert len(baseline[2]["authorities"]) == 4


@pytest.mark.parametrize("difference", ["brandContractDigest", "policyRef.digest"])
def test_policy_projection_uniqueness_rejects_conflicting_authority(
    tmp_path: Path, difference: str
):
    registry = _read_json(TEST_POLICY)
    duplicate = copy.deepcopy(registry["entries"][0])
    if difference == "brandContractDigest":
        duplicate["brandContractDigest"] = "sha256:" + ("3" * 64)
    else:
        duplicate["policyRules"]["closing-title"]["level"] = "constrained"
        policy_domain = {field: duplicate[field] for field in POLICY_DIGEST_FIELDS}
        duplicate["policyRef"]["digest"] = _digest(policy_domain)
    duplicate["entryDigest"] = _digest(
        {
            field: value
            for field, value in duplicate.items()
            if field != "entryDigest"
        }
    )
    registry["entries"].append(duplicate)

    with pytest.raises(ContractError, match="duplicate|projection|tuple"):
        _load_mutated_authority(tmp_path, registry=registry)


def test_snapshot_supported_combinations_are_duplicate_free(tmp_path: Path):
    registry = _read_json(TEST_POLICY)
    snapshot = _read_json(TEST_SNAPSHOT)
    snapshot["supportedCombinations"].append(
        copy.deepcopy(snapshot["supportedCombinations"][0])
    )
    _repin_registry_to_snapshot(registry, snapshot)

    with pytest.raises(ContractError, match="duplicate.*combination|combination.*duplicate"):
        _load_mutated_authority(
            tmp_path,
            registry=registry,
            snapshot=snapshot,
        )


@pytest.mark.parametrize("mutation", ["missing-policy-side", "missing-snapshot-side"])
def test_policy_and_snapshot_projections_must_be_exactly_equal(
    tmp_path: Path, mutation: str
):
    registry = _read_json(TEST_POLICY)
    snapshot = _read_json(TEST_SNAPSHOT)
    if mutation == "missing-policy-side":
        registry["entries"].pop()
    else:
        snapshot["supportedCombinations"].pop()
        _repin_registry_to_snapshot(registry, snapshot)

    with pytest.raises(ContractError, match="combination|projection|exact|mismatch"):
        _load_mutated_authority(
            tmp_path,
            registry=registry,
            snapshot=snapshot,
        )


def test_top_level_snapshot_pin_rejects_tampered_snapshot_authority(tmp_path: Path):
    snapshot = _read_json(TEST_SNAPSHOT)
    snapshot["reservedIds"].append("tampered-editor-root")

    with pytest.raises(ContractError, match="digest|integrity-error|pinned"):
        _load_mutated_authority(tmp_path, snapshot=snapshot)


@pytest.mark.parametrize("value", [True, 1.0, 2])
def test_export_registry_version_is_exact_integer_one(
    tmp_path: Path,
    value: Any,
):
    export_registry = _read_json(PRODUCTION_EXPORT_REGISTRY)
    export_registry["registryVersion"] = value
    export_registry["registryDigest"] = _export_registry_digest(export_registry)

    with pytest.raises(ContractError, match="registryVersion|integer|version"):
        _load_mutated_complete_authority(
            tmp_path,
            export_registry=export_registry,
        )


@pytest.mark.parametrize("location", ["root", "authority", "policyRef"])
def test_export_registry_is_closed_at_every_object_boundary(
    tmp_path: Path,
    location: str,
):
    export_registry = _read_json(PRODUCTION_EXPORT_REGISTRY)
    if location == "root":
        export_registry["unexpected"] = True
    elif location == "authority":
        export_registry["authorities"][0]["unexpected"] = True
    else:
        export_registry["authorities"][0]["policyRef"]["unexpected"] = True
    export_registry["registryDigest"] = _export_registry_digest(export_registry)

    with pytest.raises(ContractError, match="additional|closed|unknown"):
        _load_mutated_complete_authority(
            tmp_path,
            export_registry=export_registry,
        )


def test_export_registry_digest_drift_fails_closed(tmp_path: Path):
    export_registry = _read_json(PRODUCTION_EXPORT_REGISTRY)
    export_registry["registryDigest"] = "sha256:" + ("1" * 64)

    with pytest.raises(ContractError, match="registry.*digest|digest.*registry"):
        _load_mutated_complete_authority(
            tmp_path,
            export_registry=export_registry,
        )


def test_export_registry_snapshot_pin_drift_fails_after_registry_rehash(
    tmp_path: Path,
):
    export_registry = _read_json(PRODUCTION_EXPORT_REGISTRY)
    export_registry["snapshotContractDigest"] = "sha256:" + ("1" * 64)
    export_registry["registryDigest"] = _export_registry_digest(export_registry)

    with pytest.raises(ContractError, match="snapshot|pinned|digest|integrity-error"):
        _load_mutated_complete_authority(
            tmp_path,
            export_registry=export_registry,
        )


@pytest.mark.parametrize(
    "mutation",
    ["missing", "extra", "duplicate", "projection"],
)
def test_export_authorities_must_deep_exact_match_policy_entries(
    tmp_path: Path,
    mutation: str,
):
    export_registry = _read_json(PRODUCTION_EXPORT_REGISTRY)
    if mutation == "missing":
        export_registry["authorities"].pop()
    elif mutation == "extra":
        extra = copy.deepcopy(export_registry["authorities"][-1])
        extra["brandProfile"] = "unknown-brand"
        export_registry["authorities"].append(extra)
    elif mutation == "duplicate":
        export_registry["authorities"].append(
            copy.deepcopy(export_registry["authorities"][0])
        )
    else:
        export_registry["authorities"][0]["runtimeVersion"] = "9.9.9"
    export_registry["registryDigest"] = _export_registry_digest(export_registry)

    with pytest.raises(
        ContractError,
        match="authority|projection|exact|duplicate|mismatch|integrity-error",
    ):
        _load_mutated_complete_authority(
            tmp_path,
            export_registry=export_registry,
        )


def test_deep_snapshot_projection_drift_fails_three_way_exact_set(
    tmp_path: Path,
):
    registry = _read_json(PRODUCTION_POLICY)
    snapshot = _read_json(PRODUCTION_SNAPSHOT)
    export_registry = _read_json(PRODUCTION_EXPORT_REGISTRY)
    snapshot["supportedCombinations"][0]["runtimeVersion"] = "9.9.9"
    _repin_complete_authority(
        registry,
        snapshot,
        export_registry,
        sync_export_authorities=False,
    )

    with pytest.raises(
        ContractError,
        match="combination|projection|exact|mismatch|integrity-error",
    ):
        _load_mutated_complete_authority(
            tmp_path,
            registry=registry,
            snapshot=snapshot,
            export_registry=export_registry,
        )


def test_fully_resigned_stale_brand_digest_fails_task2_fresh_check(
    tmp_path: Path,
):
    registry = _read_json(PRODUCTION_POLICY)
    snapshot = _read_json(PRODUCTION_SNAPSHOT)
    export_registry = _read_json(PRODUCTION_EXPORT_REGISTRY)
    registry["entries"][0]["brandContractDigest"] = "sha256:" + ("1" * 64)
    _repin_complete_authority(registry, snapshot, export_registry)

    with pytest.raises(
        ContractError,
        match="brand|contract|Task 2|digest|integrity-error",
    ):
        _load_mutated_complete_authority(
            tmp_path,
            registry=registry,
            snapshot=snapshot,
            export_registry=export_registry,
        )


def test_fully_resigned_policy_payload_drift_fails_exact_production_contract(
    tmp_path: Path,
):
    registry = _read_json(PRODUCTION_POLICY)
    snapshot = _read_json(PRODUCTION_SNAPSHOT)
    export_registry = _read_json(PRODUCTION_EXPORT_REGISTRY)
    registry["entries"][0]["policyRules"]["comparison-data-v1"][
        "level"
    ] = "constrained"
    _repin_complete_authority(registry, snapshot, export_registry)

    with pytest.raises(
        ContractError,
        match="production|policy|payload|permission|integrity-error",
    ):
        _load_mutated_complete_authority(
            tmp_path,
            registry=registry,
            snapshot=snapshot,
            export_registry=export_registry,
        )


def test_fully_resigned_production_policy_ref_id_drift_fails_closed(
    tmp_path: Path,
):
    registry = _read_json(PRODUCTION_POLICY)
    snapshot = _read_json(PRODUCTION_SNAPSHOT)
    export_registry = _read_json(PRODUCTION_EXPORT_REGISTRY)
    registry["entries"][0]["policyRef"]["id"] = "attacker-policy-v1"
    _repin_complete_authority(registry, snapshot, export_registry)

    with pytest.raises(
        ContractError,
        match="production|policyRef|policy ref|integrity-error",
    ):
        _load_mutated_complete_authority(
            tmp_path,
            registry=registry,
            snapshot=snapshot,
            export_registry=export_registry,
        )


def test_fully_resigned_snapshot_combination_reorder_fails_closed(
    tmp_path: Path,
):
    registry = _read_json(PRODUCTION_POLICY)
    snapshot = _read_json(PRODUCTION_SNAPSHOT)
    export_registry = _read_json(PRODUCTION_EXPORT_REGISTRY)
    snapshot["supportedCombinations"].reverse()
    _repin_complete_authority(registry, snapshot, export_registry)

    with pytest.raises(
        ContractError,
        match="production|snapshot|order|projection|integrity-error",
    ):
        _load_mutated_complete_authority(
            tmp_path,
            registry=registry,
            snapshot=snapshot,
            export_registry=export_registry,
        )


@pytest.mark.parametrize(
    ("field", "mutator"),
    [
        ("attributeAllowlist", lambda value: value.append("data-attacker")),
        ("reservedSelectors", lambda value: value.append(".attacker-overlay")),
        ("reservedIds", lambda value: value.append("attacker-root")),
        ("dataKdAttributes", lambda value: value.append("data-kd-attacker")),
        (
            "goldenVectors",
            lambda value: value[0].__setitem__("name", "attacker-vector"),
        ),
    ],
)
def test_fully_resigned_snapshot_base_authority_drift_fails_closed(
    tmp_path: Path,
    field: str,
    mutator,
):
    registry = _read_json(PRODUCTION_POLICY)
    snapshot = _read_json(PRODUCTION_SNAPSHOT)
    export_registry = _read_json(PRODUCTION_EXPORT_REGISTRY)
    mutator(snapshot[field])
    _repin_complete_authority(registry, snapshot, export_registry)

    with pytest.raises(
        ContractError,
        match="production|snapshot|base|authority|integrity-error",
    ):
        _load_mutated_complete_authority(
            tmp_path,
            registry=registry,
            snapshot=snapshot,
            export_registry=export_registry,
        )
