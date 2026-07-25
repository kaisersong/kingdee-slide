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


def test_task3a_production_policy_entries_are_literal_empty():
    registry = _read_json(PRODUCTION_POLICY)
    assert registry["entries"] == [], (
        "Task 3A production policy authority must remain inert until Task 3B"
    )


def test_task3a_production_snapshot_combinations_are_literal_empty():
    snapshot = _read_json(PRODUCTION_SNAPSHOT)
    assert snapshot["supportedCombinations"] == [], (
        "Task 3A production snapshot authority must not activate a tuple"
    )


def test_task3a_production_registry_top_level_pins_the_whole_snapshot_contract():
    registry = _read_json(PRODUCTION_POLICY)
    snapshot = _read_json(PRODUCTION_SNAPSHOT)
    assert "snapshotContractDigest" in registry, (
        "policy registry must carry the top-level snapshot authority pin"
    )
    assert registry["snapshotContractDigest"] == _digest(snapshot)


def test_task3a_production_authority_contains_no_placeholder_or_test_tuple():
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


def test_public_production_loaders_successfully_load_inert_authority():
    registry = _api("load_editor_policy_registry")()
    snapshot = _api("load_snapshot_contract")()

    assert registry["registryVersion"] == 1
    assert registry["entries"] == []
    assert registry["snapshotContractDigest"] == _digest(snapshot)
    assert snapshot["contractVersion"] == 1
    assert snapshot["supportedCombinations"] == []
    assert snapshot["goldenVectors"]


def test_public_authority_api_signatures_expose_no_override_seam():
    policy_module = importlib.import_module("kingdee_slide.editor.policy")
    schema_module = importlib.import_module("kingdee_slide.editor.schema")
    expected = {
        policy_module.load_editor_policy_registry: [],
        policy_module.load_snapshot_contract: [],
        policy_module.resolve_editor_policy: ["doc"],
        schema_module.validate_editor_doc: ["value"],
    }
    for function, parameters in expected.items():
        assert list(inspect.signature(function).parameters) == parameters

    with pytest.raises(TypeError):
        policy_module.load_editor_policy_registry(TEST_POLICY)
    with pytest.raises(TypeError):
        policy_module.load_snapshot_contract(TEST_SNAPSHOT)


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
    baseline = (load_registry(), load_snapshot())

    (tmp_path / "policy-v1.json").write_text(
        TEST_POLICY.read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    (tmp_path / "editor-snapshot-contract-v1.json").write_text(
        TEST_SNAPSHOT.read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("KINGDEE_SLIDE_POLICY_PATH", str(TEST_POLICY))
    monkeypatch.setenv("KINGDEE_SLIDE_EDITOR_POLICY_PATH", str(TEST_POLICY))
    monkeypatch.setenv("KINGDEE_SLIDE_SNAPSHOT_PATH", str(TEST_SNAPSHOT))
    monkeypatch.setenv("KINGDEE_SLIDE_EDITOR_AUTHORITY_DIR", str(FIXTURES))

    assert (load_registry(), load_snapshot()) == baseline
    assert baseline[0]["entries"] == []
    assert baseline[1]["supportedCombinations"] == []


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
