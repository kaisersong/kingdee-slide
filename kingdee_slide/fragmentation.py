from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import hashlib
from importlib import resources
import json
import re
from typing import Any, Literal, TypeAlias

from .canonical_json import canonical_json_bytes
from .errors import ContractError


FragmentDerivationOperation: TypeAlias = Literal[
    "density-slide",
    "density-component",
    "retry-slide",
    "retry-component",
]
_POLICY_ID = "kingdee-fragmentation-policy-v1"
_POLICY_RESOURCE = "fragmentation-policy-v1.json"
_POLICY_RAW_SHA256 = "013f38bd9467d7bdd6c51fe4a0e29aebb69bc2705a3f43cb8b5cf11a411650f1"
_HASH_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")
_RAW_HASH_PATTERN = re.compile(r"^[0-9a-f]{64}$")
_STABLE_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
_STAGES = frozenset({"source-density", "layout-retry"})
_FAMILY_KINDS = frozenset({"multi-component", "single-collection"})
_OPERATIONS = frozenset(
    {
        "density-slide",
        "density-component",
        "retry-slide",
        "retry-component",
    }
)
_CHANGE_REASONS = {
    "missing": "expected-family-missing",
    "extra": "unexpected-family-present",
    "reorder": "family-order-changed",
    "changed": "family-record-changed",
}
_A1_ROOT_KEYS = frozenset(
    {
        "version",
        "id",
        "classifier_version",
        "registered_weight_facts",
        "chunk_limits",
        "retry_budget",
    }
)


def _require_exact_int(value: Any, expected: int, path: str) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value != expected:
        raise ContractError(f"{path} must be the literal integer {expected}")


def _require_positive_int(value: Any, path: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ContractError(f"{path} must be a positive integer")
    return value


def _require_hash(value: Any, path: str) -> str:
    if not isinstance(value, str) or not _HASH_PATTERN.fullmatch(value):
        raise ContractError(f"{path} must be sha256:<64 lowercase hex>")
    return value


def _require_raw_hash(value: Any, path: str) -> str:
    if not isinstance(value, str) or not _RAW_HASH_PATTERN.fullmatch(value):
        raise ContractError(f"{path} must be 64 lowercase hex")
    return value


def _require_stable_id(value: Any, path: str) -> str:
    if not isinstance(value, str) or not _STABLE_ID_PATTERN.fullmatch(value):
        raise ContractError(f"{path} must be a stable identity")
    return value


def _closed_mapping(
    value: Any,
    *,
    path: str,
    keys: frozenset[str],
) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ContractError(f"{path} must be an object")
    raw_keys = tuple(value)
    for raw_key in raw_keys:
        if not isinstance(raw_key, str):
            raise ContractError(f"{path} object key must be a string")
    actual = set(raw_keys)
    missing = keys - actual
    unknown = actual - keys
    if missing:
        raise ContractError(f"{path} missing field: {sorted(missing)[0]}")
    if unknown:
        raise ContractError(f"{path} unknown field: {sorted(unknown)[0]}")
    return value


def _tuple(value: Any, path: str) -> tuple[Any, ...]:
    if not isinstance(value, tuple):
        raise ContractError(f"{path} must be an immutable tuple")
    return value


def _reject_duplicate_object_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ContractError(f"duplicate fragmentation policy key: {key}")
        result[key] = value
    return result


@dataclass(frozen=True)
class FragmentPolicyRef:
    id: str
    digest: str

    def __post_init__(self) -> None:
        if not isinstance(self.id, str) or not self.id:
            raise ContractError("policy_ref.id must be non-empty text")
        _require_hash(self.digest, "policy_ref.digest")


def _approved_policy_ref() -> FragmentPolicyRef:
    return FragmentPolicyRef(
        id=_POLICY_ID,
        digest=f"sha256:{_POLICY_RAW_SHA256}",
    )


def _require_approved_policy_ref(value: Any, path: str) -> FragmentPolicyRef:
    if type(value) is not FragmentPolicyRef:
        raise ContractError(f"{path} must be exact FragmentPolicyRef")
    if type(value.id) is not str or type(value.digest) is not str:
        raise ContractError(f"{path} fields must be exact strings")
    FragmentPolicyRef.__post_init__(value)
    approved = _approved_policy_ref()
    if value.id != approved.id or value.digest != approved.digest:
        raise ContractError(f"{path} does not match frozen A1 authority")
    return value


@dataclass(frozen=True)
class FragmentationPolicy:
    version: Literal[1]
    id: Literal["kingdee-fragmentation-policy-v1"]
    classifier_version: Literal[1]
    component_weight_facts: tuple[Literal["member_count"], ...]
    item_weight_facts: tuple[Literal["member_count", "text_chars"], ...]
    multi_component_max_members: Literal[6]
    single_collection_max_members: Literal[6]
    single_collection_max_text_chars: Literal[600]
    max_rounds: Literal[3]
    raw_sha256: str
    policy_ref: FragmentPolicyRef

    def __post_init__(self) -> None:
        _require_exact_int(self.version, 1, "policy.version")
        if self.id != _POLICY_ID:
            raise ContractError(f"policy.id must be {_POLICY_ID}")
        _require_exact_int(
            self.classifier_version,
            1,
            "policy.classifier_version",
        )
        if self.component_weight_facts != ("member_count",):
            raise ContractError("policy component facts must match frozen A1")
        if self.item_weight_facts != ("member_count", "text_chars"):
            raise ContractError("policy item facts must match frozen A1")
        _require_exact_int(
            self.multi_component_max_members,
            6,
            "policy.multi_component_max_members",
        )
        _require_exact_int(
            self.single_collection_max_members,
            6,
            "policy.single_collection_max_members",
        )
        _require_exact_int(
            self.single_collection_max_text_chars,
            600,
            "policy.single_collection_max_text_chars",
        )
        _require_exact_int(self.max_rounds, 3, "policy.max_rounds")
        _require_raw_hash(self.raw_sha256, "policy.raw_sha256")
        if self.raw_sha256 != _POLICY_RAW_SHA256:
            raise ContractError("policy raw digest does not match frozen A1 authority")
        _require_approved_policy_ref(self.policy_ref, "policy_ref")


def _parse_a1_policy(raw: bytes) -> FragmentationPolicy:
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ContractError("fragmentation policy must be UTF-8") from exc
    try:
        decoded = json.loads(text, object_pairs_hook=_reject_duplicate_object_pairs)
    except ContractError:
        raise
    except (RecursionError, json.JSONDecodeError) as exc:
        raise ContractError("fragmentation policy is not strict JSON") from exc

    root = _closed_mapping(decoded, path="$", keys=_A1_ROOT_KEYS)
    _require_exact_int(root["version"], 1, "$.version")
    if root["id"] != _POLICY_ID:
        raise ContractError(f"$.id must be {_POLICY_ID}")
    _require_exact_int(root["classifier_version"], 1, "$.classifier_version")

    facts = _closed_mapping(
        root["registered_weight_facts"],
        path="$.registered_weight_facts",
        keys=frozenset({"component", "item"}),
    )
    if facts["component"] != ["member_count"]:
        raise ContractError("$.registered_weight_facts.component must match A1")
    if facts["item"] != ["member_count", "text_chars"]:
        raise ContractError("$.registered_weight_facts.item must match A1 order")

    limits = _closed_mapping(
        root["chunk_limits"],
        path="$.chunk_limits",
        keys=frozenset({"multi-component", "single-collection"}),
    )
    multi = _closed_mapping(
        limits["multi-component"],
        path="$.chunk_limits.multi-component",
        keys=frozenset({"max_members"}),
    )
    single = _closed_mapping(
        limits["single-collection"],
        path="$.chunk_limits.single-collection",
        keys=frozenset({"max_members", "max_text_chars"}),
    )
    _require_exact_int(
        multi["max_members"],
        6,
        "$.chunk_limits.multi-component.max_members",
    )
    _require_exact_int(
        single["max_members"],
        6,
        "$.chunk_limits.single-collection.max_members",
    )
    _require_exact_int(
        single["max_text_chars"],
        600,
        "$.chunk_limits.single-collection.max_text_chars",
    )
    retry = _closed_mapping(
        root["retry_budget"],
        path="$.retry_budget",
        keys=frozenset({"max_rounds"}),
    )
    _require_exact_int(retry["max_rounds"], 3, "$.retry_budget.max_rounds")

    raw_sha256 = hashlib.sha256(raw).hexdigest()
    return FragmentationPolicy(
        version=1,
        id=_POLICY_ID,
        classifier_version=1,
        component_weight_facts=("member_count",),
        item_weight_facts=("member_count", "text_chars"),
        multi_component_max_members=6,
        single_collection_max_members=6,
        single_collection_max_text_chars=600,
        max_rounds=3,
        raw_sha256=raw_sha256,
        policy_ref=FragmentPolicyRef(
            id=_POLICY_ID,
            digest=f"sha256:{raw_sha256}",
        ),
    )


def load_fragmentation_policy() -> FragmentationPolicy:
    raw = resources.files("kingdee_slide").joinpath(_POLICY_RESOURCE).read_bytes()
    return _parse_a1_policy(raw)


def validate_user_identity_seed(value: Any, path: str) -> str:
    seed = _require_stable_id(value, path)
    if len(seed) > 32:
        raise ContractError(f"user identity seed at {path} exceeds 32 characters")
    if (
        seed.startswith(("sys.", "sem.", "cmp."))
        or ".part-" in seed
        or ".retry-" in seed
    ):
        raise ContractError(f"user identity seed at {path} uses reserved namespace")
    return seed


def derive_continuation_identity(
    base_id: Any,
    *,
    operation: FragmentDerivationOperation,
    ordinal: int,
    round_number: int | None,
    owner_path: str = "$",
) -> str:
    base = _require_stable_id(base_id, owner_path)
    if ".part-" in base or ".retry-" in base:
        raise ContractError(f"derived base re-entry is forbidden at {owner_path}: {base}")
    if operation not in _OPERATIONS:
        raise ContractError(f"unknown continuation operation: {operation}")
    if isinstance(ordinal, bool) or not isinstance(ordinal, int) or not 2 <= ordinal <= 99:
        raise ContractError("continuation ordinal must be an integer from 2 to 99")

    if operation.startswith("density-"):
        if round_number is not None:
            raise ContractError("density continuation round_number must be null")
        suffix = f".part-{ordinal:02d}"
        capacity = 52 if operation == "density-slide" else 56
    else:
        if (
            isinstance(round_number, bool)
            or not isinstance(round_number, int)
            or not 1 <= round_number <= 3
        ):
            raise ContractError("retry continuation round_number must be from 1 to 3")
        suffix = f".retry-r{round_number:02d}-p{ordinal:02d}"
        capacity = 46 if operation == "retry-slide" else 50

    if len(base) > capacity:
        raise ContractError(
            f"continuation base {base!r} exceeds capacity at {owner_path}"
        )
    derived = base + suffix
    _require_stable_id(derived, owner_path)
    if operation.endswith("slide"):
        _require_stable_id(f"sem.{derived}", owner_path)
    return derived


def _canonical_operations(
    stage: str,
    family_kind: str,
) -> tuple[FragmentDerivationOperation, ...]:
    if stage == "source-density":
        if family_kind == "multi-component":
            return ("density-slide",)
        return ("density-slide", "density-component")
    if family_kind == "multi-component":
        return ("retry-slide",)
    return ("retry-slide", "retry-component")


def _validate_signature_inputs(
    *,
    policy_digest: Any,
    stage: Any,
    family_kind: Any,
    base_slide_id: Any,
    base_component_id: Any,
    operations: Any,
    round_number: Any,
    parent_signature_digest: Any,
    partitions: Any,
) -> tuple[tuple[str, ...], ...]:
    _require_hash(policy_digest, "policy_digest")
    if stage not in _STAGES:
        raise ContractError("stage is outside the closed fragmentation domain")
    if family_kind not in _FAMILY_KINDS:
        raise ContractError("family_kind is outside the closed fragmentation domain")
    _require_stable_id(base_slide_id, "base_slide_id")
    if family_kind == "multi-component":
        if base_component_id is not None:
            raise ContractError("multi-component base_component_id must be null")
    else:
        _require_stable_id(base_component_id, "base_component_id")
    operation_tuple = _tuple(operations, "operations")
    expected_operations = _canonical_operations(stage, family_kind)
    if operation_tuple != expected_operations:
        raise ContractError("operations do not match stage/family canonical operations")
    if stage == "source-density":
        if round_number is not None or parent_signature_digest is not None:
            raise ContractError(
                "source-density round_number and parent signature must be null"
            )
    else:
        if (
            isinstance(round_number, bool)
            or not isinstance(round_number, int)
            or not 1 <= round_number <= 3
        ):
            raise ContractError("layout-retry round_number must be from 1 to 3")
        _require_hash(parent_signature_digest, "parent_signature_digest")

    partition_tuple = _tuple(partitions, "partitions")
    if not partition_tuple:
        raise ContractError("partitions must be non-empty")
    seen: set[str] = set()
    for partition_index, partition in enumerate(partition_tuple):
        members = _tuple(partition, f"partitions[{partition_index}]")
        if not members:
            raise ContractError(f"partitions[{partition_index}] must be non-empty")
        for member_index, member_id in enumerate(members):
            identifier = _require_stable_id(
                member_id,
                f"partitions[{partition_index}][{member_index}]",
            )
            if identifier in seen:
                raise ContractError(f"partition member appears more than once: {identifier}")
            seen.add(identifier)
    return partition_tuple


def fragment_partition_signature(
    *,
    policy_digest: str,
    stage: Literal["source-density", "layout-retry"],
    family_kind: Literal["multi-component", "single-collection"],
    base_slide_id: str,
    base_component_id: str | None,
    operations: tuple[FragmentDerivationOperation, ...],
    round_number: int | None,
    parent_signature_digest: str | None,
    partitions: tuple[tuple[str, ...], ...],
) -> str:
    validated_partitions = _validate_signature_inputs(
        policy_digest=policy_digest,
        stage=stage,
        family_kind=family_kind,
        base_slide_id=base_slide_id,
        base_component_id=base_component_id,
        operations=operations,
        round_number=round_number,
        parent_signature_digest=parent_signature_digest,
        partitions=partitions,
    )
    domain = {
        "semanticVersion": 1,
        "policyDigest": policy_digest,
        "stage": stage,
        "familyKind": family_kind,
        "baseSlideId": base_slide_id,
        "baseComponentId": base_component_id,
        "operations": list(operations),
        "roundNumber": round_number,
        "parentSignatureDigest": parent_signature_digest,
        "partitions": [list(partition) for partition in validated_partitions],
    }
    return "sha256:" + hashlib.sha256(canonical_json_bytes(domain)).hexdigest()


@dataclass(frozen=True)
class FragmentMapping:
    ordinal: int
    slide_id: str
    semantic_key: str
    component_id: str | None
    member_ids: tuple[str, ...]

    def __post_init__(self) -> None:
        _require_positive_int(self.ordinal, "fragment.ordinal")
        slide_id = _require_stable_id(self.slide_id, "fragment.slide_id")
        semantic_key = _require_stable_id(
            self.semantic_key,
            "fragment.semantic_key",
        )
        if semantic_key != f"sem.{slide_id}":
            raise ContractError("fragment semantic_key must equal sem.<slide_id>")
        if self.component_id is not None:
            _require_stable_id(self.component_id, "fragment.component_id")
        members = _tuple(self.member_ids, "fragment.member_ids")
        if not members:
            raise ContractError("fragment.member_ids must be non-empty")
        if len(set(members)) != len(members):
            raise ContractError("fragment.member_ids must be unique")
        for index, member_id in enumerate(members):
            _require_stable_id(member_id, f"fragment.member_ids[{index}]")


def allocate_fragment_ordinals(
    *,
    policy_digest: str,
    stage: Literal["source-density", "layout-retry"],
    family_kind: Literal["multi-component", "single-collection"],
    base_slide_id: str,
    base_component_id: str | None,
    operations: tuple[FragmentDerivationOperation, ...],
    round_number: int | None,
    parent_signature_digest: str | None,
    partitions: tuple[tuple[str, ...], ...],
    signature_digest: str,
) -> tuple[FragmentMapping, ...]:
    expected_signature = fragment_partition_signature(
        policy_digest=policy_digest,
        stage=stage,
        family_kind=family_kind,
        base_slide_id=base_slide_id,
        base_component_id=base_component_id,
        operations=operations,
        round_number=round_number,
        parent_signature_digest=parent_signature_digest,
        partitions=partitions,
    )
    if signature_digest != expected_signature:
        raise ContractError("ordinal allocation requires a validated signature")
    mappings: list[FragmentMapping] = []
    slide_operation = operations[0]
    component_operation = operations[1] if len(operations) == 2 else None
    for index, partition in enumerate(partitions, start=1):
        if index == 1:
            slide_id = base_slide_id
            component_id = base_component_id
        else:
            slide_id = derive_continuation_identity(
                base_slide_id,
                operation=slide_operation,
                ordinal=index,
                round_number=round_number,
                owner_path="base_slide_id",
            )
            component_id = (
                derive_continuation_identity(
                    base_component_id,
                    operation=component_operation,
                    ordinal=index,
                    round_number=round_number,
                    owner_path="base_component_id",
                )
                if component_operation is not None
                else None
            )
        mappings.append(
            FragmentMapping(
                ordinal=index,
                slide_id=slide_id,
                semantic_key=f"sem.{slide_id}",
                component_id=component_id,
                member_ids=partition,
            )
        )
    return tuple(mappings)


@dataclass(frozen=True)
class FragmentPartitionRecord:
    stage: Literal["source-density", "layout-retry"]
    family_kind: Literal["multi-component", "single-collection"]
    base_slide_id: str
    base_component_id: str | None
    operations: tuple[FragmentDerivationOperation, ...]
    round_number: int | None
    parent_signature_digest: str | None
    input_member_ids: tuple[str, ...]
    partitions: tuple[tuple[str, ...], ...]
    fragments: tuple[FragmentMapping, ...]
    signature_digest: str

    def __post_init__(self) -> None:
        approved_policy_digest = _approved_policy_ref().digest
        partitions = _validate_signature_inputs(
            policy_digest=approved_policy_digest,
            stage=self.stage,
            family_kind=self.family_kind,
            base_slide_id=self.base_slide_id,
            base_component_id=self.base_component_id,
            operations=self.operations,
            round_number=self.round_number,
            parent_signature_digest=self.parent_signature_digest,
            partitions=self.partitions,
        )
        input_members = _tuple(self.input_member_ids, "input_member_ids")
        flattened = tuple(member for partition in partitions for member in partition)
        if flattened != input_members:
            raise ContractError("partitions must flatten exact-equal to input_member_ids")
        if len(set(input_members)) != len(input_members):
            raise ContractError("input_member_ids must contain each member exactly once")
        fragments = _tuple(self.fragments, "fragments")
        if len(fragments) != len(partitions):
            raise ContractError("fragments must have one mapping per partition")
        for index, (fragment, partition) in enumerate(
            zip(fragments, partitions, strict=True),
            start=1,
        ):
            if not isinstance(fragment, FragmentMapping):
                raise ContractError(f"fragments[{index - 1}] must be FragmentMapping")
            fragment.__post_init__()
            if fragment.ordinal != index:
                raise ContractError("fragment ordinals must be consecutive from 1")
            if fragment.member_ids != partition:
                raise ContractError("fragment member_ids must equal its partition")
            if index == 1:
                if fragment.slide_id != self.base_slide_id:
                    raise ContractError("first fragment must retain base slide identity")
                if fragment.component_id != self.base_component_id:
                    raise ContractError("first fragment must retain base component identity")
            else:
                expected_slide = derive_continuation_identity(
                    self.base_slide_id,
                    operation=self.operations[0],
                    ordinal=index,
                    round_number=self.round_number,
                    owner_path="base_slide_id",
                )
                if fragment.slide_id != expected_slide:
                    raise ContractError("derived fragment slide mapping is invalid")
                expected_component = (
                    derive_continuation_identity(
                        self.base_component_id,
                        operation=self.operations[1],
                        ordinal=index,
                        round_number=self.round_number,
                        owner_path="base_component_id",
                    )
                    if len(self.operations) == 2
                    else None
                )
                if fragment.component_id != expected_component:
                    raise ContractError("derived fragment component mapping is invalid")
        _require_hash(self.signature_digest, "signature_digest")
        expected_signature = fragment_partition_signature(
            policy_digest=approved_policy_digest,
            stage=self.stage,
            family_kind=self.family_kind,
            base_slide_id=self.base_slide_id,
            base_component_id=self.base_component_id,
            operations=self.operations,
            round_number=self.round_number,
            parent_signature_digest=self.parent_signature_digest,
            partitions=self.partitions,
        )
        if self.signature_digest != expected_signature:
            raise ContractError("fragment record signature_digest is invalid")


def _record_key(
    record: FragmentPartitionRecord,
) -> tuple[str, str, str, int]:
    return (
        record.stage,
        record.base_slide_id,
        record.base_component_id or "",
        record.round_number or 0,
    )


def _record_lineage_key(
    record: FragmentPartitionRecord,
) -> tuple[str, str, str]:
    return (
        record.family_kind,
        record.base_slide_id,
        record.base_component_id or "",
    )


@dataclass(frozen=True)
class FragmentPartitions:
    version: Literal[1]
    policy_ref: FragmentPolicyRef
    families: tuple[FragmentPartitionRecord, ...]

    def __post_init__(self) -> None:
        _require_exact_int(self.version, 1, "fragment_partitions.version")
        _require_approved_policy_ref(
            self.policy_ref,
            "fragment_partitions.policy_ref",
        )
        families = _tuple(self.families, "fragment_partitions.families")
        if not all(isinstance(record, FragmentPartitionRecord) for record in families):
            raise ContractError(
                "fragment_partitions.families must contain FragmentPartitionRecord"
            )
        for record in families:
            record.__post_init__()
        keys = tuple(_record_key(record) for record in families)
        if len(set(keys)) != len(keys):
            raise ContractError("fragment family keys must be unique")
        if keys != tuple(sorted(keys)):
            raise ContractError("fragment families must be in canonical order")
        for record in families:
            expected_signature = fragment_partition_signature(
                policy_digest=self.policy_ref.digest,
                stage=record.stage,
                family_kind=record.family_kind,
                base_slide_id=record.base_slide_id,
                base_component_id=record.base_component_id,
                operations=record.operations,
                round_number=record.round_number,
                parent_signature_digest=record.parent_signature_digest,
                partitions=record.partitions,
            )
            if record.signature_digest != expected_signature:
                raise ContractError("fragment record signature_digest is invalid")
        by_lineage: dict[
            tuple[str, str, str],
            dict[int, list[FragmentPartitionRecord]],
        ] = {}
        for record in families:
            rank = record.round_number or 0
            by_lineage.setdefault(_record_lineage_key(record), {}).setdefault(
                rank,
                [],
            ).append(record)
        for record in families:
            if record.stage != "layout-retry":
                continue
            lineage = by_lineage[_record_lineage_key(record)]
            lower_ranks = tuple(
                rank for rank in lineage if rank < record.round_number
            )
            if not lower_ranks:
                raise ContractError(
                    "layout-retry parent requires an earlier structural predecessor"
                )
            predecessors = lineage[max(lower_ranks)]
            if len(predecessors) != 1:
                raise ContractError(
                    "layout-retry requires exactly one latest structural predecessor"
                )
            predecessor = predecessors[0]
            if record.parent_signature_digest != predecessor.signature_digest:
                raise ContractError(
                    "layout-retry parent signature must equal the latest "
                    "existing structural predecessor"
                )

    def to_ir_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "policy_ref": {
                "id": self.policy_ref.id,
                "digest": self.policy_ref.digest,
            },
            "families": [
                {
                    "stage": record.stage,
                    "family_kind": record.family_kind,
                    "base_slide_id": record.base_slide_id,
                    "base_component_id": record.base_component_id,
                    "operations": list(record.operations),
                    "round_number": record.round_number,
                    "parent_signature_digest": record.parent_signature_digest,
                    "input_member_ids": list(record.input_member_ids),
                    "partitions": [
                        list(partition) for partition in record.partitions
                    ],
                    "fragments": [
                        {
                            "ordinal": fragment.ordinal,
                            "slide_id": fragment.slide_id,
                            "semantic_key": fragment.semantic_key,
                            "component_id": fragment.component_id,
                            "member_ids": list(fragment.member_ids),
                        }
                        for fragment in record.fragments
                    ],
                    "signature_digest": record.signature_digest,
                }
                for record in self.families
            ],
        }

    @classmethod
    def from_ir_dict(cls, data: Mapping[str, Any]) -> "FragmentPartitions":
        root = _closed_mapping(
            data,
            path="fragment_partitions",
            keys=frozenset({"version", "policy_ref", "families"}),
        )
        policy = _closed_mapping(
            root["policy_ref"],
            path="fragment_partitions.policy_ref",
            keys=frozenset({"id", "digest"}),
        )
        raw_families = root["families"]
        if not isinstance(raw_families, list):
            raise ContractError("fragment_partitions.families must be an array")
        families: list[FragmentPartitionRecord] = []
        record_keys = frozenset(
            {
                "stage",
                "family_kind",
                "base_slide_id",
                "base_component_id",
                "operations",
                "round_number",
                "parent_signature_digest",
                "input_member_ids",
                "partitions",
                "fragments",
                "signature_digest",
            }
        )
        fragment_keys = frozenset(
            {
                "ordinal",
                "slide_id",
                "semantic_key",
                "component_id",
                "member_ids",
            }
        )
        for record_index, raw_record in enumerate(raw_families):
            record = _closed_mapping(
                raw_record,
                path=f"fragment_partitions.families[{record_index}]",
                keys=record_keys,
            )
            raw_fragments = record["fragments"]
            if not isinstance(raw_fragments, list):
                raise ContractError(
                    f"fragment_partitions.families[{record_index}].fragments must be an array"
                )
            fragments: list[FragmentMapping] = []
            for fragment_index, raw_fragment in enumerate(raw_fragments):
                fragment = _closed_mapping(
                    raw_fragment,
                    path=(
                        f"fragment_partitions.families[{record_index}]"
                        f".fragments[{fragment_index}]"
                    ),
                    keys=fragment_keys,
                )
                member_ids = fragment["member_ids"]
                if not isinstance(member_ids, list):
                    raise ContractError("fragment member_ids must be an array")
                fragments.append(
                    FragmentMapping(
                        ordinal=fragment["ordinal"],
                        slide_id=fragment["slide_id"],
                        semantic_key=fragment["semantic_key"],
                        component_id=fragment["component_id"],
                        member_ids=tuple(member_ids),
                    )
                )
            operations = record["operations"]
            input_members = record["input_member_ids"]
            partitions = record["partitions"]
            if not isinstance(operations, list):
                raise ContractError("record.operations must be an array")
            if not isinstance(input_members, list):
                raise ContractError("record.input_member_ids must be an array")
            if not isinstance(partitions, list) or any(
                not isinstance(partition, list) for partition in partitions
            ):
                raise ContractError("record.partitions must be arrays")
            families.append(
                FragmentPartitionRecord(
                    stage=record["stage"],
                    family_kind=record["family_kind"],
                    base_slide_id=record["base_slide_id"],
                    base_component_id=record["base_component_id"],
                    operations=tuple(operations),
                    round_number=record["round_number"],
                    parent_signature_digest=record["parent_signature_digest"],
                    input_member_ids=tuple(input_members),
                    partitions=tuple(tuple(partition) for partition in partitions),
                    fragments=tuple(fragments),
                    signature_digest=record["signature_digest"],
                )
            )
        return cls(
            version=root["version"],
            policy_ref=FragmentPolicyRef(
                id=policy["id"],
                digest=policy["digest"],
            ),
            families=tuple(families),
        )


def fragment_partitions_digest(fragment_partitions: FragmentPartitions) -> str:
    if not isinstance(fragment_partitions, FragmentPartitions):
        raise ContractError("fragment_partitions_digest requires FragmentPartitions")
    logical = {
        "version": fragment_partitions.version,
        "policyRef": {
            "id": fragment_partitions.policy_ref.id,
            "digest": fragment_partitions.policy_ref.digest,
        },
        "families": [
            {
                "stage": record.stage,
                "familyKind": record.family_kind,
                "baseSlideId": record.base_slide_id,
                "baseComponentId": record.base_component_id,
                "operations": list(record.operations),
                "roundNumber": record.round_number,
                "parentSignatureDigest": record.parent_signature_digest,
                "inputMemberIds": list(record.input_member_ids),
                "partitions": [
                    list(partition) for partition in record.partitions
                ],
                "fragments": [
                    {
                        "ordinal": fragment.ordinal,
                        "slideId": fragment.slide_id,
                        "semanticKey": fragment.semantic_key,
                        "componentId": fragment.component_id,
                        "memberIds": list(fragment.member_ids),
                    }
                    for fragment in record.fragments
                ],
                "signatureDigest": record.signature_digest,
            }
            for record in fragment_partitions.families
        ],
    }
    return "sha256:" + hashlib.sha256(canonical_json_bytes(logical)).hexdigest()


@dataclass(frozen=True)
class FragmentMemberCandidate:
    member_id: str
    member_kind: Literal["component", "item"]
    weight_facts: tuple[tuple[str, int], ...]

    def __post_init__(self) -> None:
        _require_stable_id(self.member_id, "member_id")
        facts = _tuple(self.weight_facts, "weight_facts")
        expected_keys = (
            ("member_count",)
            if self.member_kind == "component"
            else ("member_count", "text_chars")
            if self.member_kind == "item"
            else ()
        )
        if not expected_keys:
            raise ContractError("member_kind must be component or item")
        if tuple(
            fact[0] if isinstance(fact, tuple) and len(fact) == 2 else None
            for fact in facts
        ) != expected_keys:
            raise ContractError("weight facts must match frozen A1 registry order")
        for key, value in facts:
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ContractError(f"weight fact {key} must be a non-negative integer")
            if key == "member_count" and value != 1:
                raise ContractError("member_count must be exactly 1")


@dataclass(frozen=True)
class FragmentFamilyCandidate:
    family_key: str
    family_kind: Literal["multi-component", "single-collection"]
    base_slide_id: str
    base_component_id: str | None
    members: tuple[FragmentMemberCandidate, ...]

    def __post_init__(self) -> None:
        _require_stable_id(self.family_key, "family_key")
        _require_stable_id(self.base_slide_id, "base_slide_id")
        if self.family_kind not in _FAMILY_KINDS:
            raise ContractError("family_kind is outside the closed domain")
        if self.family_kind == "multi-component":
            if self.base_component_id is not None:
                raise ContractError("multi-component base_component_id must be null")
            expected_member_kind = "component"
        else:
            _require_stable_id(self.base_component_id, "base_component_id")
            expected_member_kind = "item"
        members = _tuple(self.members, "members")
        if not members:
            raise ContractError("fragment candidate family must be non-empty")
        if not all(isinstance(member, FragmentMemberCandidate) for member in members):
            raise ContractError("members must contain FragmentMemberCandidate")
        for member in members:
            member.__post_init__()
        if any(member.member_kind != expected_member_kind for member in members):
            raise ContractError("candidate member kind does not match family kind")
        member_ids = tuple(member.member_id for member in members)
        if len(set(member_ids)) != len(member_ids):
            raise ContractError("candidate member IDs must be unique")


@dataclass(frozen=True)
class FragmentCandidateProjection:
    version: Literal[1]
    scenario: Literal["standard", "meeting-report"]
    families: tuple[FragmentFamilyCandidate, ...]

    def __post_init__(self) -> None:
        _require_exact_int(self.version, 1, "projection.version")
        if self.scenario not in {"standard", "meeting-report"}:
            raise ContractError("projection scenario is outside the closed domain")
        families = _tuple(self.families, "projection.families")
        if not all(isinstance(family, FragmentFamilyCandidate) for family in families):
            raise ContractError(
                "projection families must contain FragmentFamilyCandidate"
            )
        for family in families:
            family.__post_init__()
        family_keys = tuple(family.family_key for family in families)
        if len(set(family_keys)) != len(family_keys):
            raise ContractError("projection family_key values must be unique")
        if family_keys != tuple(sorted(family_keys)):
            raise ContractError("projection families must be canonically sorted")
        persisted_keys = tuple(
            (
                family.base_slide_id,
                family.base_component_id or "",
            )
            for family in families
        )
        if len(set(persisted_keys)) != len(persisted_keys):
            raise ContractError("projection persisted family identities must be unique")


def replay_fragment_candidate_projection(
    projection: FragmentCandidateProjection,
) -> FragmentCandidateProjection:
    if not isinstance(projection, FragmentCandidateProjection):
        raise ContractError(
            "stored projection must be FragmentCandidateProjection"
        )
    try:
        replayed_families: list[FragmentFamilyCandidate] = []
        for family in _tuple(projection.families, "projection.families"):
            if not isinstance(family, FragmentFamilyCandidate):
                raise ContractError(
                    "projection families must contain FragmentFamilyCandidate"
                )
            replayed_members: list[FragmentMemberCandidate] = []
            for member in _tuple(family.members, "members"):
                if not isinstance(member, FragmentMemberCandidate):
                    raise ContractError(
                        "members must contain FragmentMemberCandidate"
                    )
                replayed_members.append(
                    FragmentMemberCandidate(
                        member_id=member.member_id,
                        member_kind=member.member_kind,
                        weight_facts=member.weight_facts,
                    )
                )
            replayed_families.append(
                FragmentFamilyCandidate(
                    family_key=family.family_key,
                    family_kind=family.family_kind,
                    base_slide_id=family.base_slide_id,
                    base_component_id=family.base_component_id,
                    members=tuple(replayed_members),
                )
            )
        return FragmentCandidateProjection(
            version=projection.version,
            scenario=projection.scenario,
            families=tuple(replayed_families),
        )
    except ContractError:
        raise
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        raise ContractError(
            f"stored projection exact-type replay failed: {exc}"
        ) from exc


def _partition_family(
    family: FragmentFamilyCandidate,
    policy: FragmentationPolicy,
) -> tuple[tuple[str, ...], ...]:
    partitions: list[tuple[str, ...]] = []
    current: list[str] = []
    current_text_chars = 0
    for member in family.members:
        facts = dict(member.weight_facts)
        text_chars = facts.get("text_chars", 0)
        member_limit = (
            policy.multi_component_max_members
            if family.family_kind == "multi-component"
            else policy.single_collection_max_members
        )
        exceeds = len(current) + 1 > member_limit
        if family.family_kind == "single-collection":
            exceeds = exceeds or (
                current_text_chars + text_chars
                > policy.single_collection_max_text_chars
            )
        if current and exceeds:
            partitions.append(tuple(current))
            current = []
            current_text_chars = 0
        current.append(member.member_id)
        current_text_chars += text_chars
    if current:
        partitions.append(tuple(current))
    return tuple(partitions)


def expected_source_fragment_partition_records(
    projection: FragmentCandidateProjection,
    frozen_policy: FragmentationPolicy,
) -> tuple[FragmentPartitionRecord, ...]:
    if not isinstance(projection, FragmentCandidateProjection):
        raise ContractError(
            "classifier projection must be FragmentCandidateProjection"
        )
    projection.__post_init__()
    if not isinstance(frozen_policy, FragmentationPolicy):
        raise ContractError("classifier policy must be FragmentationPolicy")
    # Re-run the constructor invariants for caller-created values.
    frozen_policy.__post_init__()

    records: list[FragmentPartitionRecord] = []
    for family in projection.families:
        partitions = _partition_family(family, frozen_policy)
        operations = _canonical_operations("source-density", family.family_kind)
        signature = fragment_partition_signature(
            policy_digest=frozen_policy.policy_ref.digest,
            stage="source-density",
            family_kind=family.family_kind,
            base_slide_id=family.base_slide_id,
            base_component_id=family.base_component_id,
            operations=operations,
            round_number=None,
            parent_signature_digest=None,
            partitions=partitions,
        )
        fragments = allocate_fragment_ordinals(
            policy_digest=frozen_policy.policy_ref.digest,
            stage="source-density",
            family_kind=family.family_kind,
            base_slide_id=family.base_slide_id,
            base_component_id=family.base_component_id,
            operations=operations,
            round_number=None,
            parent_signature_digest=None,
            partitions=partitions,
            signature_digest=signature,
        )
        records.append(
            FragmentPartitionRecord(
                stage="source-density",
                family_kind=family.family_kind,
                base_slide_id=family.base_slide_id,
                base_component_id=family.base_component_id,
                operations=operations,
                round_number=None,
                parent_signature_digest=None,
                input_member_ids=tuple(
                    member.member_id for member in family.members
                ),
                partitions=partitions,
                fragments=fragments,
                signature_digest=signature,
            )
        )
    return tuple(sorted(records, key=_record_key))


@dataclass(frozen=True)
class FragmentFamilyKey:
    stage: Literal["source-density", "layout-retry"]
    base_slide_id: str
    base_component_id: str | None
    round_number: int | None

    def __post_init__(self) -> None:
        if self.stage not in _STAGES:
            raise ContractError("comparison family key stage is invalid")
        _require_stable_id(self.base_slide_id, "comparison key base_slide_id")
        if self.base_component_id is not None:
            _require_stable_id(
                self.base_component_id,
                "comparison key base_component_id",
            )
        if self.stage == "source-density":
            if self.round_number is not None:
                raise ContractError("source-density comparison key round must be null")
        elif (
            isinstance(self.round_number, bool)
            or not isinstance(self.round_number, int)
            or not 1 <= self.round_number <= 3
        ):
            raise ContractError("layout-retry comparison key round is invalid")


def _family_key(record: FragmentPartitionRecord) -> FragmentFamilyKey:
    return FragmentFamilyKey(
        stage=record.stage,
        base_slide_id=record.base_slide_id,
        base_component_id=record.base_component_id,
        round_number=record.round_number,
    )


def _family_key_tuple(key: FragmentFamilyKey) -> tuple[str, str, str, int]:
    return (
        key.stage,
        key.base_slide_id,
        key.base_component_id or "",
        key.round_number or 0,
    )


@dataclass(frozen=True)
class FragmentPartitionChange:
    kind: Literal["missing", "extra", "reorder", "changed"]
    key: FragmentFamilyKey
    reason: Literal[
        "expected-family-missing",
        "unexpected-family-present",
        "family-order-changed",
        "family-record-changed",
    ]
    actual_signature_digest: str | None
    expected_signature_digest: str | None
    actual_fragments: tuple[FragmentMapping, ...]
    expected_fragments: tuple[FragmentMapping, ...]
    actual_index: int | None
    expected_index: int | None

    def __post_init__(self) -> None:
        if self.kind not in _CHANGE_REASONS:
            raise ContractError("comparison change kind is invalid")
        if self.reason != _CHANGE_REASONS[self.kind]:
            raise ContractError(
                f"comparison reason does not match {self.kind} change"
            )
        if not isinstance(self.key, FragmentFamilyKey):
            raise ContractError("comparison change key must be FragmentFamilyKey")
        actual_fragments = _tuple(
            self.actual_fragments,
            "comparison.actual_fragments",
        )
        expected_fragments = _tuple(
            self.expected_fragments,
            "comparison.expected_fragments",
        )
        if not all(
            isinstance(fragment, FragmentMapping)
            for fragment in (*actual_fragments, *expected_fragments)
        ):
            raise ContractError("comparison fragments must contain FragmentMapping")
        if self.kind == "missing":
            if (
                self.actual_signature_digest is not None
                or actual_fragments
                or self.expected_signature_digest is None
                or not expected_fragments
            ):
                raise ContractError("missing comparison must contain expected side only")
            _require_hash(
                self.expected_signature_digest,
                "comparison.expected_signature_digest",
            )
        elif self.kind == "extra":
            if (
                self.expected_signature_digest is not None
                or expected_fragments
                or self.actual_signature_digest is None
                or not actual_fragments
            ):
                raise ContractError("extra comparison must contain actual side only")
            _require_hash(
                self.actual_signature_digest,
                "comparison.actual_signature_digest",
            )
        else:
            _require_hash(
                self.actual_signature_digest,
                "comparison.actual_signature_digest",
            )
            _require_hash(
                self.expected_signature_digest,
                "comparison.expected_signature_digest",
            )
            if not actual_fragments or not expected_fragments:
                raise ContractError(f"{self.kind} comparison requires both sides")

        if self.kind == "reorder":
            actual_index = _require_positive_or_zero_int(
                self.actual_index,
                "comparison.actual_index",
            )
            expected_index = _require_positive_or_zero_int(
                self.expected_index,
                "comparison.expected_index",
            )
            if actual_index == expected_index:
                raise ContractError("reorder comparison indexes must differ")
        elif self.actual_index is not None or self.expected_index is not None:
            raise ContractError(f"{self.kind} comparison indexes must be null")


def _require_positive_or_zero_int(value: Any, path: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ContractError(f"{path} must be a non-negative integer")
    return value


def _change_sort_key(
    change: FragmentPartitionChange,
) -> tuple[str, str, str, int, str]:
    return (*_family_key_tuple(change.key), change.kind)


@dataclass(frozen=True)
class MatchingFragmentPartitions:
    outcome: Literal["equal"] = "equal"
    changes: tuple[()] = ()

    def __post_init__(self) -> None:
        if self.outcome != "equal" or self.changes != ():
            raise ContractError("equal comparison must have empty changes")


@dataclass(frozen=True)
class StructuralReplanFragmentPartitions:
    outcome: Literal["structural-replan"] = "structural-replan"
    changes: tuple[FragmentPartitionChange, ...] = ()

    def __post_init__(self) -> None:
        if self.outcome != "structural-replan":
            raise ContractError("structural comparison outcome is invalid")
        changes = _tuple(self.changes, "comparison.changes")
        if not changes:
            raise ContractError("structural-replan comparison requires nonempty changes")
        if not all(isinstance(change, FragmentPartitionChange) for change in changes):
            raise ContractError("comparison changes must contain change records")
        if changes != tuple(sorted(changes, key=_change_sort_key)):
            raise ContractError("comparison changes must be canonically ordered")


FragmentPartitionComparison: TypeAlias = (
    MatchingFragmentPartitions | StructuralReplanFragmentPartitions
)


def _validated_record_tuple(
    value: Any,
    path: str,
) -> tuple[FragmentPartitionRecord, ...]:
    records = _tuple(value, path)
    if not all(isinstance(record, FragmentPartitionRecord) for record in records):
        raise ContractError(f"{path} must contain FragmentPartitionRecord")
    for record in records:
        record.__post_init__()
    keys = tuple(_record_key(record) for record in records)
    if len(set(keys)) != len(keys):
        raise ContractError(f"{path} family keys must be unique")
    return records


def compare_fragment_partition_records(
    actual: tuple[FragmentPartitionRecord, ...],
    expected: tuple[FragmentPartitionRecord, ...],
) -> FragmentPartitionComparison:
    actual_records = _validated_record_tuple(actual, "actual")
    expected_records = _validated_record_tuple(expected, "expected")
    actual_by_key = {_record_key(record): record for record in actual_records}
    expected_by_key = {_record_key(record): record for record in expected_records}
    actual_keys = set(actual_by_key)
    expected_keys = set(expected_by_key)

    joined_equal = actual_keys == expected_keys and all(
        actual_by_key[key] == expected_by_key[key] for key in actual_keys
    )
    changes: list[FragmentPartitionChange] = []
    if joined_equal:
        actual_indexes = {
            _record_key(record): index for index, record in enumerate(actual_records)
        }
        expected_indexes = {
            _record_key(record): index for index, record in enumerate(expected_records)
        }
        for key in sorted(actual_keys):
            if actual_indexes[key] == expected_indexes[key]:
                continue
            record = actual_by_key[key]
            changes.append(
                FragmentPartitionChange(
                    kind="reorder",
                    key=_family_key(record),
                    reason="family-order-changed",
                    actual_signature_digest=record.signature_digest,
                    expected_signature_digest=record.signature_digest,
                    actual_fragments=record.fragments,
                    expected_fragments=record.fragments,
                    actual_index=actual_indexes[key],
                    expected_index=expected_indexes[key],
                )
            )
    else:
        for key in sorted(expected_keys - actual_keys):
            record = expected_by_key[key]
            changes.append(
                FragmentPartitionChange(
                    kind="missing",
                    key=_family_key(record),
                    reason="expected-family-missing",
                    actual_signature_digest=None,
                    expected_signature_digest=record.signature_digest,
                    actual_fragments=(),
                    expected_fragments=record.fragments,
                    actual_index=None,
                    expected_index=None,
                )
            )
        for key in sorted(actual_keys - expected_keys):
            record = actual_by_key[key]
            changes.append(
                FragmentPartitionChange(
                    kind="extra",
                    key=_family_key(record),
                    reason="unexpected-family-present",
                    actual_signature_digest=record.signature_digest,
                    expected_signature_digest=None,
                    actual_fragments=record.fragments,
                    expected_fragments=(),
                    actual_index=None,
                    expected_index=None,
                )
            )
        for key in sorted(actual_keys & expected_keys):
            actual_record = actual_by_key[key]
            expected_record = expected_by_key[key]
            if actual_record == expected_record:
                continue
            changes.append(
                FragmentPartitionChange(
                    kind="changed",
                    key=_family_key(actual_record),
                    reason="family-record-changed",
                    actual_signature_digest=actual_record.signature_digest,
                    expected_signature_digest=expected_record.signature_digest,
                    actual_fragments=actual_record.fragments,
                    expected_fragments=expected_record.fragments,
                    actual_index=None,
                    expected_index=None,
                )
            )

    if not changes:
        return MatchingFragmentPartitions()
    return StructuralReplanFragmentPartitions(
        changes=tuple(sorted(changes, key=_change_sort_key))
    )
