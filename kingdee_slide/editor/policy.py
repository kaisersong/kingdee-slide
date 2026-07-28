from __future__ import annotations

import copy
import hashlib
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError

from kingdee_slide.errors import ContractError

from .hashes import _normalize_json, canonical_json_bytes
from .types import EditorPolicy, StaticSnapshot


_POLICY_PATH = Path(__file__).with_name("policy-v1.json")
_SNAPSHOT_PATH = Path(__file__).with_name("editor-snapshot-contract-v1.json")
_EXPORT_ELIGIBILITY_PATH = Path(__file__).with_name(
    "export-eligibility-registry-v1.json"
)
_HASH_PREFIX = "sha256:"
_SNAPSHOT_SCHEMA_V1_DIGEST = (
    "sha256:b210705f8ed8c2e2343e91cc6dac1e1d97fe5b59e283358531c1d604b24caba7"
)
_SNAPSHOT_BASE_V1_DIGEST = (
    "sha256:47ef99a7f1539c46b143b9eec8df8f5eb1cf144d2b538e26dc16c3ab60733d9d"
)
_REGISTRY_FIELDS = frozenset(
    {"registryVersion", "snapshotContractDigest", "entries"}
)
_ENTRY_FIELDS = frozenset(
    {
        "schemaVersion",
        "policyVersion",
        "runtimeVersion",
        "brandProfile",
        "brandContractDigest",
        "scenario",
        "snapshotContractDigest",
        "policyRef",
        "permissionLevels",
        "allowedComponentTypes",
        "allowedPolicyRefs",
        "componentPolicyRefs",
        "slideTextPolicyRefs",
        "policyRules",
        "entryDigest",
    }
)
_POLICY_REF_FIELDS = frozenset({"id", "digest"})
_SNAPSHOT_FIELDS = frozenset(
    {
        "contractVersion",
        "canonicalization",
        "snapshotSchema",
        "attributeAllowlist",
        "reservedSelectors",
        "reservedIds",
        "dataKdAttributes",
        "supportedCombinations",
        "goldenVectors",
    }
)
_CANONICAL_FIELDS = frozenset(
    {
        "algorithm",
        "version",
        "numberSerialization",
        "unicodeNormalization",
        "newlineNormalization",
        "safeIntegerMin",
        "safeIntegerMax",
    }
)
_COMBINATION_FIELDS = frozenset(
    {
        "schemaVersion",
        "policyVersion",
        "runtimeVersion",
        "brandProfile",
        "scenario",
    }
)
_GOLDEN_FIELDS = frozenset({"name", "snapshot", "canonical", "sha256"})
_V1_PERMISSION_LEVELS = frozenset(
    {"locked", "constrained", "data-only", "agent-only"}
)
_PROJECTION_FIELDS = (
    "schemaVersion",
    "policyVersion",
    "runtimeVersion",
    "brandProfile",
    "scenario",
)
_EXPORT_REGISTRY_FIELDS = frozenset(
    {
        "registryVersion",
        "snapshotContractDigest",
        "authorities",
        "registryDigest",
    }
)
_EXPORT_AUTHORITY_FIELDS = frozenset(
    {
        "schemaVersion",
        "policyVersion",
        "runtimeVersion",
        "brandProfile",
        "scenario",
        "brandContractDigest",
        "policyRef",
    }
)
_PRODUCTION_COMPONENT_TYPES = (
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
_PRODUCTION_SLIDE_ROLES = (
    "cover",
    "agenda",
    "section",
    "content",
    "closing",
    "legal",
)
_PRODUCTION_TUPLES = (
    ("kingdee-standard-v1", "standard"),
    ("kingdee-standard-v1", "meeting-report"),
    ("group-standard-2024", "standard"),
    ("group-standard-2024", "meeting-report"),
)


def _integrity_error(message: str) -> ContractError:
    return ContractError(f"integrity-error: {message}")


def _require_closed(value: Any, fields: frozenset[str], path: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ContractError(f"{path} must be an object")
    unknown = set(value) - fields
    missing = fields - set(value)
    if unknown:
        raise ContractError(f"additional property violates closed contract at {path}")
    if missing:
        raise ContractError(f"required field missing at {path}: {sorted(missing)[0]}")
    return value


def _require_positive_int(value: Any, path: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ContractError(f"{path} must be a positive integer")
    return value


def _require_string_list(value: Any, path: str, *, nonempty: bool = True) -> list[str]:
    if (
        not isinstance(value, list)
        or (nonempty and not value)
        or any(not isinstance(item, str) or not item for item in value)
    ):
        raise ContractError(f"{path} must be an array of non-empty strings")
    if len(set(value)) != len(value):
        raise ContractError(f"{path} must not contain duplicates")
    return value


def _require_hash(value: Any, path: str) -> str:
    if (
        not isinstance(value, str)
        or not value.startswith(_HASH_PREFIX)
        or len(value) != 71
        or any(character not in "0123456789abcdef" for character in value[7:])
    ):
        raise ContractError(f"{path} must be sha256:<64 lowercase hex>")
    return value


def _require_raw_sha256(value: Any, path: str) -> str:
    if (
        not isinstance(value, str)
        or len(value) != 64
        or any(character not in "0123456789abcdef" for character in value)
    ):
        raise ContractError(f"{path} must be 64 lowercase hexadecimal characters")
    return value


def _require_nonempty_text(value: Any, path: str) -> str:
    if not isinstance(value, str) or not value:
        raise ContractError(f"{path} must be non-empty text")
    return value


def _strict_data(path: Path) -> dict[str, Any]:
    from .schema import _decode_editor_doc_json

    try:
        decoded = _decode_editor_doc_json(path.read_bytes())
    except OSError as exc:
        raise ContractError(f"cannot load versioned editor data: {path}") from exc
    return dict(decoded)


def _digest(value: Mapping[str, Any]) -> str:
    return _HASH_PREFIX + hashlib.sha256(canonical_json_bytes(value)).hexdigest()


def _policy_rules(entry: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "allowedComponentTypes": entry["allowedComponentTypes"],
        "allowedPolicyRefs": entry["allowedPolicyRefs"],
        "componentPolicyRefs": entry["componentPolicyRefs"],
        "permissionLevels": entry["permissionLevels"],
        "policyRules": entry["policyRules"],
        "slideTextPolicyRefs": entry["slideTextPolicyRefs"],
        "snapshotContractDigest": entry["snapshotContractDigest"],
    }


def _validate_editor_policy_registry(
    registry: Mapping[str, Any],
) -> dict[str, Any]:
    _require_closed(registry, _REGISTRY_FIELDS, "policy registry")
    if type(registry["registryVersion"]) is not int or registry["registryVersion"] != 1:
        raise ContractError("policy registryVersion must equal 1")
    snapshot_contract_digest = _require_hash(
        registry["snapshotContractDigest"],
        "policy registry.snapshotContractDigest",
    )
    entries = registry["entries"]
    if not isinstance(entries, list):
        raise ContractError("policy registry entries must be an array")

    seen_tuples: set[tuple[Any, ...]] = set()
    for index, raw_entry in enumerate(entries):
        path_label = f"policy registry entries[{index}]"
        entry = _require_closed(raw_entry, _ENTRY_FIELDS, path_label)
        _require_positive_int(entry["schemaVersion"], f"{path_label}.schemaVersion")
        _require_positive_int(entry["policyVersion"], f"{path_label}.policyVersion")
        for field in ("runtimeVersion", "brandProfile", "scenario"):
            _require_nonempty_text(entry[field], f"{path_label}.{field}")
        _require_hash(entry["brandContractDigest"], f"{path_label}.brandContractDigest")
        _require_hash(
            entry["snapshotContractDigest"], f"{path_label}.snapshotContractDigest"
        )
        if entry["snapshotContractDigest"] != snapshot_contract_digest:
            raise _integrity_error(
                f"entry snapshot contract digest is not pinned at {path_label}"
            )
        policy_ref = _require_closed(
            entry["policyRef"], _POLICY_REF_FIELDS, f"{path_label}.policyRef"
        )
        if not isinstance(policy_ref["id"], str) or not policy_ref["id"]:
            raise ContractError(f"{path_label}.policyRef.id must be non-empty text")
        _require_hash(policy_ref["digest"], f"{path_label}.policyRef.digest")
        _require_hash(entry["entryDigest"], f"{path_label}.entryDigest")
        expected_policy_digest = _digest(_policy_rules(entry))
        if policy_ref["digest"] != expected_policy_digest:
            raise _integrity_error(f"policy digest mismatch at {path_label}")
        entry_domain = {key: value for key, value in entry.items() if key != "entryDigest"}
        if entry["entryDigest"] != _digest(entry_domain):
            raise _integrity_error(f"entry digest mismatch at {path_label}")

        permission_levels = set(
            _require_string_list(
                entry["permissionLevels"],
                f"{path_label}.permissionLevels",
            )
        )
        if permission_levels != _V1_PERMISSION_LEVELS:
            raise ContractError(
                f"{path_label}.permissionLevels must equal the closed v1 "
                "permission domain"
            )
        _require_string_list(
            entry["allowedComponentTypes"], f"{path_label}.allowedComponentTypes"
        )
        _require_string_list(entry["allowedPolicyRefs"], f"{path_label}.allowedPolicyRefs")
        component_policy_refs = entry["componentPolicyRefs"]
        if (
            not isinstance(component_policy_refs, Mapping)
            or set(component_policy_refs) != set(entry["allowedComponentTypes"])
            or any(
                not isinstance(value, str) or not value
                for value in component_policy_refs.values()
            )
        ):
            raise ContractError(
                f"{path_label}.componentPolicyRefs must exactly map allowed component types"
            )
        slide_text_policy_refs = entry["slideTextPolicyRefs"]
        expected_roles = {"cover", "agenda", "section", "content", "closing", "legal"}
        if not isinstance(slide_text_policy_refs, Mapping) or set(
            slide_text_policy_refs
        ) != expected_roles:
            raise ContractError(
                f"{path_label}.slideTextPolicyRefs must exactly map all slide roles"
            )
        for role, role_policy in slide_text_policy_refs.items():
            _require_closed(
                role_policy,
                frozenset({"title", "subtitle"}),
                f"{path_label}.slideTextPolicyRefs.{role}",
            )
            if any(
                not isinstance(value, str) or not value
                for value in role_policy.values()
            ):
                raise ContractError(
                    f"{path_label}.slideTextPolicyRefs.{role} values must be text"
                )
        policy_rules = entry["policyRules"]
        if not isinstance(policy_rules, Mapping) or set(policy_rules) != set(
            entry["allowedPolicyRefs"]
        ):
            raise ContractError(
                f"{path_label}.policyRules must exactly map allowed policy refs"
            )
        for policy_name, raw_rule in policy_rules.items():
            rule = _require_closed(
                raw_rule,
                frozenset({"level"}),
                f"{path_label}.policyRules.{policy_name}",
            )
            level = _require_nonempty_text(
                rule["level"],
                f"{path_label}.policyRules.{policy_name}.level",
            )
            if level not in permission_levels:
                raise ContractError(
                    f"{path_label}.policyRules.{policy_name}.level is unknown"
                )
        referenced_policy_names = set(component_policy_refs.values())
        referenced_policy_names.update(
            value
            for role_policy in slide_text_policy_refs.values()
            for value in role_policy.values()
        )
        if referenced_policy_names != set(entry["allowedPolicyRefs"]):
            raise ContractError(
                f"{path_label} policy mappings and allowedPolicyRefs disagree"
            )
        key = tuple(entry[field] for field in _PROJECTION_FIELDS)
        if key in seen_tuples:
            raise ContractError(
                f"duplicate five-dimensional policy projection at {path_label}"
            )
        seen_tuples.add(key)
    return copy.deepcopy(registry)


def _resolve_editor_policy(
    doc: Mapping[str, Any],
    registry: Mapping[str, Any],
    snapshot_contract: Mapping[str, Any],
) -> EditorPolicy:
    validated_registry, _validated_snapshot = _validate_editor_authority(
        registry,
        snapshot_contract,
    )
    if not isinstance(doc, Mapping):
        raise _integrity_error("document policy input must be an object")
    if type(doc.get("schemaVersion")) is not int or type(
        doc.get("policyVersion")
    ) is not int:
        raise _integrity_error("schemaVersion and policyVersion must be integers")
    for field in (
        "runtimeVersion",
        "brandProfile",
        "brandContractDigest",
        "scenario",
    ):
        if not isinstance(doc.get(field), str) or not doc[field]:
            raise _integrity_error(f"{field} must be non-empty text")
    try:
        policy_ref = doc["policyRef"]
        if not isinstance(policy_ref, Mapping):
            raise _integrity_error("document policyRef must be an object")
        if not isinstance(policy_ref.get("id"), str) or not isinstance(
            policy_ref.get("digest"), str
        ):
            raise _integrity_error("document policyRef is malformed")
        key = (
            doc["schemaVersion"],
            doc["policyVersion"],
            doc["runtimeVersion"],
            doc["brandProfile"],
            doc["brandContractDigest"],
            doc["scenario"],
            policy_ref["id"],
            policy_ref["digest"],
        )
    except (KeyError, TypeError) as exc:
        raise _integrity_error("document policy tuple is incomplete") from exc

    for entry in validated_registry["entries"]:
        candidate = (
            entry["schemaVersion"],
            entry["policyVersion"],
            entry["runtimeVersion"],
            entry["brandProfile"],
            entry["brandContractDigest"],
            entry["scenario"],
            entry["policyRef"]["id"],
            entry["policyRef"]["digest"],
        )
        if key == candidate:
            return copy.deepcopy(entry)
    raise _integrity_error("unsupported schema/policy/runtime/brand/scenario tuple")


def _validate_snapshot_contract(
    contract: Mapping[str, Any],
) -> dict[str, Any]:
    _require_closed(contract, _SNAPSHOT_FIELDS, "snapshot contract")
    if type(contract["contractVersion"]) is not int or contract["contractVersion"] != 1:
        raise ContractError("snapshot contractVersion must equal 1")

    canonical = _require_closed(
        contract["canonicalization"], _CANONICAL_FIELDS, "snapshot canonicalization"
    )
    for field in (
        "algorithm",
        "numberSerialization",
        "unicodeNormalization",
        "newlineNormalization",
    ):
        _require_nonempty_text(canonical[field], f"snapshot canonicalization.{field}")
    if type(canonical["version"]) is not int:
        raise ContractError("snapshot canonicalization.version must be an integer")
    for field in ("safeIntegerMin", "safeIntegerMax"):
        if type(canonical[field]) is not int:
            raise ContractError(
                f"snapshot canonicalization.{field} must be an integer"
            )
    expected_canonical = {
        "algorithm": "RFC8785-JCS",
        "version": 1,
        "numberSerialization": "ECMAScript-Number",
        "unicodeNormalization": "NFC",
        "newlineNormalization": "CRLF-or-CR-to-LF",
        "safeIntegerMin": -((2**53) - 1),
        "safeIntegerMax": (2**53) - 1,
    }
    if dict(canonical) != expected_canonical:
        raise ContractError("snapshot canonicalization contract mismatch")

    snapshot_schema = contract["snapshotSchema"]
    if not isinstance(snapshot_schema, Mapping) or not snapshot_schema:
        raise ContractError("snapshotSchema must be a non-empty schema object")
    try:
        Draft202012Validator.check_schema(snapshot_schema)
    except SchemaError as exc:
        raise ContractError(f"invalid snapshotSchema: {exc.message}") from exc
    if _digest(snapshot_schema) != _SNAPSHOT_SCHEMA_V1_DIGEST:
        raise _integrity_error("snapshotSchema v1 digest mismatch")

    for field in (
        "attributeAllowlist",
        "reservedSelectors",
        "reservedIds",
        "dataKdAttributes",
    ):
        _require_string_list(contract[field], f"snapshot contract.{field}")

    combinations = contract["supportedCombinations"]
    if not isinstance(combinations, list):
        raise ContractError("supportedCombinations must be an array")
    seen_combinations: set[tuple[Any, ...]] = set()
    for index, raw_combination in enumerate(combinations):
        combination = _require_closed(
            raw_combination,
            _COMBINATION_FIELDS,
            f"supportedCombinations[{index}]",
        )
        _require_positive_int(
            combination["schemaVersion"],
            f"supportedCombinations[{index}].schemaVersion",
        )
        _require_positive_int(
            combination["policyVersion"],
            f"supportedCombinations[{index}].policyVersion",
        )
        for field in ("runtimeVersion", "brandProfile", "scenario"):
            _require_nonempty_text(
                combination[field], f"supportedCombinations[{index}].{field}"
            )
        key = tuple(combination[field] for field in _PROJECTION_FIELDS)
        if key in seen_combinations:
            raise ContractError(f"duplicate snapshot supported combination: {key}")
        seen_combinations.add(key)

    vectors = contract["goldenVectors"]
    if not isinstance(vectors, list) or not vectors:
        raise ContractError("snapshot goldenVectors must be a non-empty array")
    for index, raw_vector in enumerate(vectors):
        vector = _require_closed(raw_vector, _GOLDEN_FIELDS, f"goldenVectors[{index}]")
        _require_nonempty_text(vector["name"], f"goldenVectors[{index}].name")
        _require_nonempty_text(
            vector["canonical"], f"goldenVectors[{index}].canonical"
        )
        _require_raw_sha256(vector["sha256"], f"goldenVectors[{index}].sha256")
        if not isinstance(vector["snapshot"], Mapping):
            raise ContractError(f"goldenVectors[{index}].snapshot must be an object")
        actual = canonical_json_bytes(vector["snapshot"])
        if vector["canonical"] != actual.decode("utf-8"):
            raise _integrity_error(f"snapshot canonical vector mismatch: {vector['name']}")
        if hashlib.sha256(actual).hexdigest() != vector["sha256"]:
            raise _integrity_error(f"snapshot hash vector mismatch: {vector['name']}")

    return copy.deepcopy(contract)


def _validate_editor_authority(
    registry: Mapping[str, Any],
    snapshot_contract: Mapping[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    validated_registry = _validate_editor_policy_registry(registry)
    validated_snapshot = _validate_snapshot_contract(snapshot_contract)

    actual_snapshot_digest = _digest(validated_snapshot)
    if validated_registry["snapshotContractDigest"] != actual_snapshot_digest:
        raise _integrity_error(
            "snapshot contract digest is not pinned by the policy registry"
        )

    policy_projections = {
        tuple(entry[field] for field in _PROJECTION_FIELDS)
        for entry in validated_registry["entries"]
    }
    snapshot_projections = {
        tuple(combination[field] for field in _PROJECTION_FIELDS)
        for combination in validated_snapshot["supportedCombinations"]
    }
    if policy_projections != snapshot_projections:
        raise _integrity_error(
            "policy and snapshot supported combination projections must exactly match"
        )
    return validated_registry, validated_snapshot


def _authority_projection(entry: Mapping[str, Any]) -> tuple[Any, ...]:
    return (
        entry["schemaVersion"],
        entry["policyVersion"],
        entry["runtimeVersion"],
        entry["brandProfile"],
        entry["scenario"],
        entry["brandContractDigest"],
        entry["policyRef"]["id"],
        entry["policyRef"]["digest"],
    )


def _validate_export_eligibility_registry(
    export_registry: Mapping[str, Any],
) -> dict[str, Any]:
    _require_closed(
        export_registry,
        _EXPORT_REGISTRY_FIELDS,
        "export eligibility registry",
    )
    if (
        type(export_registry["registryVersion"]) is not int
        or export_registry["registryVersion"] != 1
    ):
        raise ContractError("export eligibility registryVersion must equal integer 1")
    _require_hash(
        export_registry["snapshotContractDigest"],
        "export eligibility registry.snapshotContractDigest",
    )
    _require_hash(
        export_registry["registryDigest"],
        "export eligibility registry.registryDigest",
    )
    authorities = export_registry["authorities"]
    if not isinstance(authorities, list):
        raise ContractError("export eligibility authorities must be an array")

    seen: set[tuple[Any, ...]] = set()
    for index, raw_authority in enumerate(authorities):
        path_label = f"export eligibility authorities[{index}]"
        authority = _require_closed(
            raw_authority,
            _EXPORT_AUTHORITY_FIELDS,
            path_label,
        )
        _require_positive_int(
            authority["schemaVersion"],
            f"{path_label}.schemaVersion",
        )
        _require_positive_int(
            authority["policyVersion"],
            f"{path_label}.policyVersion",
        )
        for field in ("runtimeVersion", "brandProfile", "scenario"):
            _require_nonempty_text(authority[field], f"{path_label}.{field}")
        _require_hash(
            authority["brandContractDigest"],
            f"{path_label}.brandContractDigest",
        )
        policy_ref = _require_closed(
            authority["policyRef"],
            _POLICY_REF_FIELDS,
            f"{path_label}.policyRef",
        )
        _require_nonempty_text(policy_ref["id"], f"{path_label}.policyRef.id")
        _require_hash(policy_ref["digest"], f"{path_label}.policyRef.digest")
        projection = _authority_projection(authority)
        if projection in seen:
            raise ContractError(
                f"duplicate export eligibility authority tuple at {path_label}"
            )
        seen.add(projection)

    registry_domain = {
        field: value
        for field, value in export_registry.items()
        if field != "registryDigest"
    }
    if export_registry["registryDigest"] != _digest(registry_domain):
        raise _integrity_error("export eligibility registry digest mismatch")
    return copy.deepcopy(export_registry)


def _expected_production_policy_rules(scenario: str) -> dict[str, dict[str, str]]:
    slide_levels = {
        "cover": "constrained",
        "agenda": "locked",
        "section": "constrained",
        "content": "constrained",
        "closing": "locked" if scenario == "standard" else "constrained",
        "legal": "locked",
    }
    component_levels = {
        **{
            component_type: "constrained"
            for component_type in (
                "statement",
                "bullet-list",
                "info-cards",
                "metrics",
                "bar-chart",
                "donut-chart",
            )
        },
        **{
            component_type: "agent-only"
            for component_type in _PRODUCTION_COMPONENT_TYPES[6:]
        },
    }
    return {
        **{
            f"{role}-{field}": {"level": level}
            for role, level in slide_levels.items()
            for field in ("title", "subtitle")
        },
        **{
            f"{component_type}-data-v1": {"level": level}
            for component_type, level in component_levels.items()
        },
    }


def _validate_production_authority(
    registry: Mapping[str, Any],
    snapshot_contract: Mapping[str, Any],
) -> None:
    from kingdee_slide.brand.contract import brand_contract_digest

    expected_five = [
        (1, 1, "1.0.0", brand_profile, scenario)
        for brand_profile, scenario in _PRODUCTION_TUPLES
    ]
    actual_five = [
        tuple(entry[field] for field in _PROJECTION_FIELDS)
        for entry in registry["entries"]
    ]
    if actual_five != expected_five:
        raise _integrity_error("production policy tuple order or projection mismatch")
    expected_combinations = [
        {
            field: value
            for field, value in zip(_PROJECTION_FIELDS, projection, strict=True)
        }
        for projection in expected_five
    ]
    if snapshot_contract["supportedCombinations"] != expected_combinations:
        raise _integrity_error(
            "production snapshot combination order or projection mismatch"
        )
    snapshot_base = {
        field: value
        for field, value in snapshot_contract.items()
        if field != "supportedCombinations"
    }
    if _digest(snapshot_base) != _SNAPSHOT_BASE_V1_DIGEST:
        raise _integrity_error("production snapshot base authority digest mismatch")

    allowed_slide_refs = [
        reference
        for role in _PRODUCTION_SLIDE_ROLES
        for reference in (f"{role}-title", f"{role}-subtitle")
    ]
    allowed_component_refs = [
        f"{component_type}-data-v1"
        for component_type in _PRODUCTION_COMPONENT_TYPES
    ]
    component_policy_refs = {
        component_type: f"{component_type}-data-v1"
        for component_type in _PRODUCTION_COMPONENT_TYPES
    }
    slide_text_policy_refs = {
        role: {
            "title": f"{role}-title",
            "subtitle": f"{role}-subtitle",
        }
        for role in _PRODUCTION_SLIDE_ROLES
    }
    for entry in registry["entries"]:
        if entry["policyRef"]["id"] != "kingdee-editor-policy-v1":
            raise _integrity_error("production policyRef.id mismatch")
        if entry["brandContractDigest"] != brand_contract_digest(
            entry["brandProfile"]
        ):
            raise _integrity_error(
                "production brand contract digest does not match fresh Task 2 authority"
            )
        expected_payload = {
            "permissionLevels": [
                "locked",
                "constrained",
                "data-only",
                "agent-only",
            ],
            "allowedComponentTypes": list(_PRODUCTION_COMPONENT_TYPES),
            "allowedPolicyRefs": allowed_slide_refs + allowed_component_refs,
            "componentPolicyRefs": component_policy_refs,
            "slideTextPolicyRefs": slide_text_policy_refs,
            "policyRules": _expected_production_policy_rules(entry["scenario"]),
        }
        for field, expected in expected_payload.items():
            if entry[field] != expected:
                raise _integrity_error(
                    f"production policy payload mismatch at {field}"
                )


def _validate_complete_editor_authority(
    registry: Mapping[str, Any],
    snapshot_contract: Mapping[str, Any],
    export_registry: Mapping[str, Any],
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    validated_registry, validated_snapshot = _validate_editor_authority(
        registry,
        snapshot_contract,
    )
    validated_export = _validate_export_eligibility_registry(export_registry)
    actual_snapshot_digest = _digest(validated_snapshot)
    if validated_export["snapshotContractDigest"] != actual_snapshot_digest:
        raise _integrity_error(
            "export eligibility snapshot contract digest is not pinned"
        )
    policy_authorities = [
        _authority_projection(entry)
        for entry in validated_registry["entries"]
    ]
    export_authorities = [
        _authority_projection(authority)
        for authority in validated_export["authorities"]
    ]
    if export_authorities != policy_authorities:
        raise _integrity_error(
            "export eligibility authorities must exactly match policy entries"
        )
    _validate_production_authority(validated_registry, validated_snapshot)
    return validated_registry, validated_snapshot, validated_export


def _load_editor_authority(
    policy_path: str | Path,
    snapshot_path: str | Path,
) -> tuple[dict[str, Any], dict[str, Any]]:
    registry = _strict_data(Path(policy_path))
    snapshot_contract = _strict_data(Path(snapshot_path))
    return _validate_editor_authority(registry, snapshot_contract)


def _load_complete_editor_authority(
    policy_path: str | Path,
    snapshot_path: str | Path,
    export_registry_path: str | Path,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    registry = _strict_data(Path(policy_path))
    snapshot_contract = _strict_data(Path(snapshot_path))
    export_registry = _strict_data(Path(export_registry_path))
    return _validate_complete_editor_authority(
        registry,
        snapshot_contract,
        export_registry,
    )


def _load_production_complete_editor_authority(
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    return _load_complete_editor_authority(
        _POLICY_PATH,
        _SNAPSHOT_PATH,
        _EXPORT_ELIGIBILITY_PATH,
    )


def _load_production_editor_authority() -> tuple[dict[str, Any], dict[str, Any]]:
    registry, snapshot_contract, _export_registry = (
        _load_production_complete_editor_authority()
    )
    return registry, snapshot_contract


def load_editor_policy_registry() -> dict[str, Any]:
    registry, _snapshot_contract, _export_registry = (
        _load_production_complete_editor_authority()
    )
    return registry


def load_snapshot_contract() -> dict[str, Any]:
    _registry, snapshot_contract, _export_registry = (
        _load_production_complete_editor_authority()
    )
    return snapshot_contract


def load_export_eligibility_registry() -> dict[str, Any]:
    _registry, _snapshot_contract, export_registry = (
        _load_production_complete_editor_authority()
    )
    return export_registry


def resolve_editor_policy(doc: Mapping[str, Any]) -> EditorPolicy:
    registry, snapshot_contract = _load_production_editor_authority()
    return _resolve_editor_policy(doc, registry, snapshot_contract)


def validate_static_snapshot(snapshot: StaticSnapshot) -> StaticSnapshot:
    normalized = _normalize_json(snapshot)
    if not isinstance(normalized, dict):
        raise ContractError("StaticSnapshot must be an object")
    contract = load_snapshot_contract()
    validator = Draft202012Validator(contract["snapshotSchema"])
    errors = sorted(validator.iter_errors(normalized), key=lambda item: list(item.path))
    if errors:
        error = errors[0]
        path = "$" + "".join(
            f"[{item}]" if isinstance(item, int) else f".{item}" for item in error.path
        )
        if error.validator == "additionalProperties":
            raise ContractError(
                f"additional property violates closed StaticSnapshot at {path}; "
                f"outerHTML and editor UI are not contract data"
            )
        raise ContractError(f"StaticSnapshot violation at {path}: {error.message}")
    if type(normalized["contractVersion"]) is not int:
        raise ContractError("StaticSnapshot contractVersion must be integer 1")

    allowed_attributes = frozenset(contract["attributeAllowlist"])
    identities: dict[str, str] = {}
    binding_paths: dict[str, str] = {}

    def register_unique(
        registry: dict[str, str], value: str, path: str, label: str
    ) -> None:
        first = registry.get(value)
        if first is not None:
            raise ContractError(
                f"duplicate {label}: {value} at {path}; first seen at {first}"
            )
        registry[value] = path

    for slide_index, slide in enumerate(normalized["slides"]):
        slide_path = f"slides[{slide_index}]"
        register_unique(
            identities, slide["id"], f"{slide_path}.id", "identity"
        )
        for component_index, component in enumerate(slide["components"]):
            register_unique(
                identities,
                component["id"],
                f"{slide_path}.components[{component_index}].id",
                "identity",
            )
        for binding_index, binding in enumerate(slide["bindings"]):
            register_unique(
                binding_paths,
                binding["path"],
                f"{slide_path}.bindings[{binding_index}].path",
                "binding",
            )
        for derived_index, derived in enumerate(slide["derived"]):
            register_unique(
                binding_paths,
                derived["path"],
                f"{slide_path}.derived[{derived_index}].path",
                "binding",
            )

        locked_keys: set[str] = set()
        for locked_index, locked in enumerate(slide["locked"]):
            if locked["key"] in locked_keys:
                raise ContractError(
                    f"duplicate locked key at {slide_path}.locked[{locked_index}]"
                )
            locked_keys.add(locked["key"])

        attribute_keys: set[tuple[str, str]] = set()
        for attribute_index, attribute in enumerate(slide["attributes"]):
            if attribute["name"] not in allowed_attributes:
                raise ContractError(
                    "StaticSnapshot unknown attribute at "
                    f"slides[{slide_index}].attributes[{attribute_index}]"
                )
            key = (attribute["path"], attribute["name"])
            if key in attribute_keys:
                raise ContractError(
                    f"duplicate StaticSnapshot attribute at "
                    f"{slide_path}.attributes[{attribute_index}]"
                )
            attribute_keys.add(key)
    return normalized


__all__ = [
    "load_export_eligibility_registry",
    "load_editor_policy_registry",
    "load_snapshot_contract",
    "resolve_editor_policy",
    "validate_static_snapshot",
]
