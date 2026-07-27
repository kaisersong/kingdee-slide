from __future__ import annotations

from dataclasses import replace
import hashlib
import importlib
import importlib.resources
import inspect
import json
from pathlib import Path

import pytest

from kingdee_slide.errors import ContractError


POLICY_RAW = b"""{
  "version": 1,
  "id": "kingdee-fragmentation-policy-v1",
  "classifier_version": 1,
  "registered_weight_facts": {
    "component": [
      "member_count"
    ],
    "item": [
      "member_count",
      "text_chars"
    ]
  },
  "chunk_limits": {
    "multi-component": {
      "max_members": 6
    },
    "single-collection": {
      "max_members": 6,
      "max_text_chars": 600
    }
  },
  "retry_budget": {
    "max_rounds": 3
  }
}
"""
POLICY_RAW_SHA256 = "013f38bd9467d7bdd6c51fe4a0e29aebb69bc2705a3f43cb8b5cf11a411650f1"
ZERO_POLICY_DIGEST = "sha256:" + ("0" * 64)
SIGNATURE_CANONICAL = (
    b'{"baseComponentId":null,"baseSlideId":"slide-a",'
    b'"familyKind":"multi-component","operations":["density-slide"],'
    b'"parentSignatureDigest":null,"partitions":[["cmp-a","cmp-b"],["cmp-c"]],'
    b'"policyDigest":"sha256:0000000000000000000000000000000000000000000000000000000000000000",'
    b'"roundNumber":null,"semanticVersion":1,"stage":"source-density"}'
)
SIGNATURE_RAW_SHA256 = "f77a8a0e4c081b9c1c0aa312728dfcb0829ed2add65261ad641462de98d2c66e"


def _fragmentation():
    try:
        return importlib.import_module("kingdee_slide.fragmentation")
    except ModuleNotFoundError as exc:
        if exc.name == "kingdee_slide.fragmentation":
            raise AssertionError(
                "TASK_1B0_FRAGMENTATION_INTERFACE_MISSING"
            ) from None
        raise


def _component_projection(*, family_count: int = 1, member_count: int = 7):
    api = _fragmentation()
    families = tuple(
        api.FragmentFamilyCandidate(
            family_key=f"family-{family_index:02d}",
            family_kind="multi-component",
            base_slide_id=f"slide-{family_index:02d}",
            base_component_id=None,
            members=tuple(
                api.FragmentMemberCandidate(
                    member_id=f"cmp-{family_index:02d}-{member_index:02d}",
                    member_kind="component",
                    weight_facts=(("member_count", 1),),
                )
                for member_index in range(1, member_count + 1)
            ),
        )
        for family_index in range(1, family_count + 1)
    )
    return api.FragmentCandidateProjection(
        version=1,
        scenario="standard",
        families=families,
    )


def _item_projection(text_char_counts: tuple[int, ...]):
    api = _fragmentation()
    return api.FragmentCandidateProjection(
        version=1,
        scenario="meeting-report",
        families=(
            api.FragmentFamilyCandidate(
                family_key="recommendations",
                family_kind="single-collection",
                base_slide_id="slide-topic",
                base_component_id="cmp.topic.recommendations",
                members=tuple(
                    api.FragmentMemberCandidate(
                        member_id=f"item-{index:02d}",
                        member_kind="item",
                        weight_facts=(
                            ("member_count", 1),
                            ("text_chars", text_chars),
                        ),
                    )
                    for index, text_chars in enumerate(text_char_counts, start=1)
                ),
            ),
        ),
    )


def _records(projection):
    api = _fragmentation()
    return api.expected_source_fragment_partition_records(
        projection,
        api.load_fragmentation_policy(),
    )


def _layout_retry_record(
    source_record,
    *,
    round_number: int,
    parent_signature_digest: str,
    base_slide_id: str | None = None,
):
    api = _fragmentation()
    policy = api.load_fragmentation_policy()
    slide_id = base_slide_id or source_record.base_slide_id
    operations = (
        ("retry-slide",)
        if source_record.family_kind == "multi-component"
        else ("retry-slide", "retry-component")
    )
    signature = api.fragment_partition_signature(
        policy_digest=policy.policy_ref.digest,
        stage="layout-retry",
        family_kind=source_record.family_kind,
        base_slide_id=slide_id,
        base_component_id=source_record.base_component_id,
        operations=operations,
        round_number=round_number,
        parent_signature_digest=parent_signature_digest,
        partitions=source_record.partitions,
    )
    fragments = api.allocate_fragment_ordinals(
        policy_digest=policy.policy_ref.digest,
        stage="layout-retry",
        family_kind=source_record.family_kind,
        base_slide_id=slide_id,
        base_component_id=source_record.base_component_id,
        operations=operations,
        round_number=round_number,
        parent_signature_digest=parent_signature_digest,
        partitions=source_record.partitions,
        signature_digest=signature,
    )
    return api.FragmentPartitionRecord(
        stage="layout-retry",
        family_kind=source_record.family_kind,
        base_slide_id=slide_id,
        base_component_id=source_record.base_component_id,
        operations=operations,
        round_number=round_number,
        parent_signature_digest=parent_signature_digest,
        input_member_ids=source_record.input_member_ids,
        partitions=source_record.partitions,
        fragments=fragments,
        signature_digest=signature,
    )


def _canonical_records(*records):
    return tuple(
        sorted(
            records,
            key=lambda record: (
                record.stage,
                record.base_slide_id,
                record.base_component_id or "",
                record.round_number or 0,
            ),
        )
    )


def test_fragmentation_policy_literal_bytes_and_typed_authority_are_exact():
    api = _fragmentation()
    raw = importlib.resources.files("kingdee_slide").joinpath(
        "fragmentation-policy-v1.json"
    ).read_bytes()

    assert raw == POLICY_RAW
    assert hashlib.sha256(raw).hexdigest() == POLICY_RAW_SHA256
    policy = api.load_fragmentation_policy()
    assert policy.version == 1
    assert policy.id == "kingdee-fragmentation-policy-v1"
    assert policy.classifier_version == 1
    assert policy.component_weight_facts == ("member_count",)
    assert policy.item_weight_facts == ("member_count", "text_chars")
    assert policy.multi_component_max_members == 6
    assert policy.single_collection_max_members == 6
    assert policy.single_collection_max_text_chars == 600
    assert policy.max_rounds == 3
    assert policy.raw_sha256 == POLICY_RAW_SHA256
    assert policy.policy_ref == api.FragmentPolicyRef(
        id="kingdee-fragmentation-policy-v1",
        digest="sha256:" + POLICY_RAW_SHA256,
    )


def test_fragmentation_policy_constructor_cannot_reuse_digest_with_different_values():
    api = _fragmentation()
    policy = api.load_fragmentation_policy()
    with pytest.raises(ContractError, match="policy|A1|max"):
        replace(policy, single_collection_max_text_chars=601)
    with pytest.raises(ContractError, match="digest|sha"):
        replace(policy, raw_sha256="f" * 64)
    with pytest.raises(ContractError, match="facts|A1|policy"):
        replace(policy, item_weight_facts=("text_chars", "member_count"))


def test_classifier_accepts_closed_projection_without_scenario_modules():
    records = _records(_component_projection(member_count=7))

    assert len(records) == 1
    record = records[0]
    assert record.stage == "source-density"
    assert record.family_kind == "multi-component"
    assert record.partitions == (
        tuple(f"cmp-01-{index:02d}" for index in range(1, 7)),
        ("cmp-01-07",),
    )
    assert [mapping.ordinal for mapping in record.fragments] == [1, 2]
    assert [mapping.slide_id for mapping in record.fragments] == [
        "slide-01",
        "slide-01.part-02",
    ]
    assert all(mapping.component_id is None for mapping in record.fragments)


@pytest.mark.parametrize(
    ("counts", "expected"),
    [
        ((599,), (("item-01",),)),
        ((600,), (("item-01",),)),
        ((601,), (("item-01",),)),
        ((300, 300), (("item-01", "item-02"),)),
        ((300, 301), (("item-01",), ("item-02",))),
        ((1, 1, 1, 1, 1, 1), (("item-01", "item-02", "item-03", "item-04", "item-05", "item-06"),)),
        (
            (1, 1, 1, 1, 1, 1, 1),
            (
                ("item-01", "item-02", "item-03", "item-04", "item-05", "item-06"),
                ("item-07",),
            ),
        ),
    ],
)
def test_ordered_greedy_classifier_has_literal_member_and_character_boundaries(
    counts: tuple[int, ...], expected: tuple[tuple[str, ...], ...]
):
    record = _records(_item_projection(counts))[0]
    assert record.partitions == expected
    assert record.fragments[0].component_id == "cmp.topic.recommendations"
    for index, mapping in enumerate(record.fragments[1:], start=2):
        assert mapping.component_id == f"cmp.topic.recommendations.part-{index:02d}"
        assert mapping.slide_id == f"slide-topic.part-{index:02d}"
        assert mapping.semantic_key == f"sem.slide-topic.part-{index:02d}"


@pytest.mark.parametrize(
    "factory",
    [
        lambda api: api.FragmentMemberCandidate(
            member_id="cmp-a",
            member_kind="component",
            weight_facts=(("member_count", True),),
        ),
        lambda api: api.FragmentMemberCandidate(
            member_id="cmp-a",
            member_kind="component",
            weight_facts=(("member_count", -1),),
        ),
        lambda api: api.FragmentMemberCandidate(
            member_id="cmp-a",
            member_kind="component",
            weight_facts=(("unknown", 1),),
        ),
        lambda api: api.FragmentMemberCandidate(
            member_id="item-a",
            member_kind="item",
            weight_facts=(("text_chars", 1), ("member_count", 1)),
        ),
        lambda api: api.FragmentFamilyCandidate(
            family_key="empty",
            family_kind="multi-component",
            base_slide_id="slide-a",
            base_component_id=None,
            members=(),
        ),
    ],
)
def test_classifier_candidate_dtos_are_closed_and_immutable(factory):
    with pytest.raises(ContractError):
        factory(_fragmentation())


def test_fragment_partition_signature_matches_literal_semantic_v1_golden():
    api = _fragmentation()
    digest = api.fragment_partition_signature(
        policy_digest=ZERO_POLICY_DIGEST,
        stage="source-density",
        family_kind="multi-component",
        base_slide_id="slide-a",
        base_component_id=None,
        operations=("density-slide",),
        round_number=None,
        parent_signature_digest=None,
        partitions=(("cmp-a", "cmp-b"), ("cmp-c",)),
    )

    assert hashlib.sha256(SIGNATURE_CANONICAL).hexdigest() == SIGNATURE_RAW_SHA256
    assert digest == "sha256:" + SIGNATURE_RAW_SHA256


def test_fragment_signature_changes_only_for_semantic_domain_changes():
    api = _fragmentation()
    kwargs = {
        "policy_digest": ZERO_POLICY_DIGEST,
        "stage": "source-density",
        "family_kind": "multi-component",
        "base_slide_id": "slide-a",
        "base_component_id": None,
        "operations": ("density-slide",),
        "round_number": None,
        "parent_signature_digest": None,
        "partitions": (("cmp-a", "cmp-b"), ("cmp-c",)),
    }
    baseline = api.fragment_partition_signature(**kwargs)
    changes = [
        ("policy_digest", "sha256:" + ("1" * 64)),
        ("base_slide_id", "slide-b"),
        ("partitions", (("cmp-a",), ("cmp-b", "cmp-c"))),
    ]
    for key, value in changes:
        changed = dict(kwargs)
        changed[key] = value
        assert api.fragment_partition_signature(**changed) != baseline


def test_fragment_partitions_ir_wire_is_closed_snake_case_and_digest_is_logical():
    api = _fragmentation()
    policy = api.load_fragmentation_policy()
    record = _records(_component_projection(member_count=7))[0]
    envelope = api.FragmentPartitions(
        version=1,
        policy_ref=policy.policy_ref,
        families=(record,),
    )

    wire = envelope.to_ir_dict()
    assert set(wire) == {"version", "policy_ref", "families"}
    assert set(wire["policy_ref"]) == {"id", "digest"}
    assert set(wire["families"][0]) == {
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
    assert set(wire["families"][0]["fragments"][0]) == {
        "ordinal",
        "slide_id",
        "semantic_key",
        "component_id",
        "member_ids",
    }
    assert not any(any(character.isupper() for character in key) for key in wire)
    restored = api.FragmentPartitions.from_ir_dict(wire)
    assert restored == envelope
    digest = api.fragment_partitions_digest(envelope)
    assert digest.startswith("sha256:") and len(digest) == 71
    changed_record = _records(_component_projection(member_count=6))[0]
    changed = api.FragmentPartitions(
        version=1,
        policy_ref=policy.policy_ref,
        families=(changed_record,),
    )
    assert api.fragment_partitions_digest(changed) != digest


@pytest.mark.parametrize(
    "mutator",
    [
        lambda wire: wire.update({"policyRef": wire.pop("policy_ref")}),
        lambda wire: wire["families"][0].pop("base_component_id"),
        lambda wire: wire["families"][0].update({"round": None}),
        lambda wire: wire["families"][0]["fragments"][0].update({"slideId": "slide-a"}),
    ],
)
def test_fragment_partitions_ir_wire_rejects_alias_unknown_and_missing_fields(mutator):
    api = _fragmentation()
    policy = api.load_fragmentation_policy()
    envelope = api.FragmentPartitions(
        version=1,
        policy_ref=policy.policy_ref,
        families=(_records(_component_projection(member_count=7))[0],),
    )
    wire = json.loads(json.dumps(envelope.to_ir_dict()))
    mutator(wire)
    with pytest.raises(ContractError, match="field|closed|missing|unknown"):
        api.FragmentPartitions.from_ir_dict(wire)


def test_fragment_partitions_accepts_exact_previous_stage_retry_chain():
    api = _fragmentation()
    policy = api.load_fragmentation_policy()
    source = _records(_component_projection(member_count=7))[0]
    round_1 = _layout_retry_record(
        source,
        round_number=1,
        parent_signature_digest=source.signature_digest,
    )
    round_2 = _layout_retry_record(
        source,
        round_number=2,
        parent_signature_digest=round_1.signature_digest,
    )

    envelope = api.FragmentPartitions(
        version=1,
        policy_ref=policy.policy_ref,
        families=_canonical_records(source, round_1, round_2),
    )

    assert envelope.families == _canonical_records(source, round_1, round_2)


def test_fragment_partitions_rejects_future_retry_parent():
    api = _fragmentation()
    policy = api.load_fragmentation_policy()
    source = _records(_component_projection(member_count=7))[0]
    round_2 = _layout_retry_record(
        source,
        round_number=2,
        parent_signature_digest=source.signature_digest,
    )
    round_1 = _layout_retry_record(
        source,
        round_number=1,
        parent_signature_digest=round_2.signature_digest,
    )

    with pytest.raises(ContractError, match="previous|parent|round"):
        api.FragmentPartitions(
            version=1,
            policy_ref=policy.policy_ref,
            families=_canonical_records(source, round_1, round_2),
        )


@pytest.mark.parametrize("lineage_difference", ["base", "family"])
def test_fragment_partitions_rejects_retry_parent_from_different_lineage(
    lineage_difference,
):
    api = _fragmentation()
    policy = api.load_fragmentation_policy()
    sources = _records(_component_projection(family_count=2, member_count=7))
    other_source = (
        sources[1]
        if lineage_difference == "base"
        else _records(_item_projection((1,)))[0]
    )
    round_1 = _layout_retry_record(
        sources[0],
        round_number=1,
        parent_signature_digest=other_source.signature_digest,
    )

    with pytest.raises(ContractError, match="same base|lineage|parent"):
        api.FragmentPartitions(
            version=1,
            policy_ref=policy.policy_ref,
            families=_canonical_records(sources[0], other_source, round_1),
        )


def test_fragment_partitions_rejects_self_parent_retry_record():
    api = _fragmentation()
    policy = api.load_fragmentation_policy()
    source = _records(_component_projection(member_count=7))[0]
    round_1 = _layout_retry_record(
        source,
        round_number=1,
        parent_signature_digest=source.signature_digest,
    )
    object.__setattr__(
        round_1,
        "parent_signature_digest",
        round_1.signature_digest,
    )

    with pytest.raises(ContractError, match="signature|parent"):
        api.FragmentPartitions(
            version=1,
            policy_ref=policy.policy_ref,
            families=_canonical_records(source, round_1),
        )


def test_fragment_partitions_accepts_source_as_latest_existing_parent_for_round_2():
    api = _fragmentation()
    policy = api.load_fragmentation_policy()
    source = _records(_component_projection(member_count=7))[0]
    round_2 = _layout_retry_record(
        source,
        round_number=2,
        parent_signature_digest=source.signature_digest,
    )

    envelope = api.FragmentPartitions(
        version=1,
        policy_ref=policy.policy_ref,
        families=_canonical_records(source, round_2),
    )

    assert envelope.families == _canonical_records(source, round_2)


def test_fragment_partitions_accepts_round_1_as_latest_existing_parent_for_round_3():
    api = _fragmentation()
    policy = api.load_fragmentation_policy()
    source = _records(_component_projection(member_count=7))[0]
    round_1 = _layout_retry_record(
        source,
        round_number=1,
        parent_signature_digest=source.signature_digest,
    )
    round_3 = _layout_retry_record(
        source,
        round_number=3,
        parent_signature_digest=round_1.signature_digest,
    )

    envelope = api.FragmentPartitions(
        version=1,
        policy_ref=policy.policy_ref,
        families=_canonical_records(source, round_1, round_3),
    )

    assert envelope.families == _canonical_records(source, round_1, round_3)


def test_fragment_partitions_rejects_stale_parent_when_newer_predecessor_exists():
    api = _fragmentation()
    policy = api.load_fragmentation_policy()
    source = _records(_component_projection(member_count=7))[0]
    round_1 = _layout_retry_record(
        source,
        round_number=1,
        parent_signature_digest=source.signature_digest,
    )
    round_2 = _layout_retry_record(
        source,
        round_number=2,
        parent_signature_digest=source.signature_digest,
    )

    with pytest.raises(ContractError, match="previous|missing|parent"):
        api.FragmentPartitions(
            version=1,
            policy_ref=policy.policy_ref,
            families=_canonical_records(source, round_1, round_2),
        )


def test_fragment_partitions_rejects_retry_without_earlier_structural_predecessor():
    api = _fragmentation()
    policy = api.load_fragmentation_policy()
    source = _records(_component_projection(member_count=7))[0]
    round_1 = _layout_retry_record(
        source,
        round_number=1,
        parent_signature_digest=ZERO_POLICY_DIGEST,
    )

    with pytest.raises(ContractError, match="previous|missing|parent"):
        api.FragmentPartitions(
            version=1,
            policy_ref=policy.policy_ref,
            families=(round_1,),
        )


@pytest.mark.parametrize("duplicate_kind", ["source", "retry-rank"])
def test_fragment_partitions_rejects_duplicate_rank_or_source(duplicate_kind):
    api = _fragmentation()
    policy = api.load_fragmentation_policy()
    source = _records(_component_projection(member_count=7))[0]
    round_1 = _layout_retry_record(
        source,
        round_number=1,
        parent_signature_digest=source.signature_digest,
    )
    families = (
        _canonical_records(source, source, round_1)
        if duplicate_kind == "source"
        else _canonical_records(source, round_1, round_1)
    )

    with pytest.raises(ContractError, match="unique|duplicate"):
        api.FragmentPartitions(
            version=1,
            policy_ref=policy.policy_ref,
            families=families,
        )


def test_fragment_partitions_rejects_noncanonical_family_order_but_comparator_reports_it():
    api = _fragmentation()
    policy = api.load_fragmentation_policy()
    records = _records(_component_projection(family_count=3, member_count=1))
    swapped = (records[1], records[0], records[2])

    with pytest.raises(ContractError, match="order|canonical"):
        api.FragmentPartitions(
            version=1,
            policy_ref=policy.policy_ref,
            families=swapped,
        )
    result = api.compare_fragment_partition_records(swapped, records)
    assert isinstance(result, api.StructuralReplanFragmentPartitions)
    assert [(change.kind, change.actual_index, change.expected_index) for change in result.changes] == [
        ("reorder", 1, 0),
        ("reorder", 0, 1),
    ]


def test_record_comparator_accepts_records_only_and_is_deterministic():
    api = _fragmentation()
    records = _records(_component_projection(family_count=3, member_count=1))

    equal = api.compare_fragment_partition_records(records, records)
    assert equal == api.MatchingFragmentPartitions()

    missing = api.compare_fragment_partition_records(records[:2], records)
    assert [(change.kind, change.reason) for change in missing.changes] == [
        ("missing", "expected-family-missing")
    ]
    assert missing.changes[0].actual_signature_digest is None
    assert missing.changes[0].expected_signature_digest == records[2].signature_digest
    assert missing.changes[0].actual_index is None
    assert missing.changes[0].expected_index is None

    extra = api.compare_fragment_partition_records(records, records[:2])
    assert [(change.kind, change.reason) for change in extra.changes] == [
        ("extra", "unexpected-family-present")
    ]

    cycle = (records[1], records[2], records[0])
    reordered = api.compare_fragment_partition_records(cycle, records)
    assert [(change.key.base_slide_id, change.actual_index, change.expected_index) for change in reordered.changes] == [
        ("slide-01", 2, 0),
        ("slide-02", 0, 1),
        ("slide-03", 1, 2),
    ]

    changed_record = _records(_component_projection(member_count=7))[0]
    changed = api.compare_fragment_partition_records(
        (changed_record,),
        (records[0],),
    )
    assert [(change.kind, change.reason) for change in changed.changes] == [
        ("changed", "family-record-changed")
    ]
    assert changed.changes[0].actual_index is None
    assert changed.changes[0].expected_index is None
    assert changed == api.compare_fragment_partition_records(
        (changed_record,),
        (records[0],),
    )


def test_record_comparator_revalidates_each_record_closed_invariant():
    api = _fragmentation()
    record = _records(_component_projection(member_count=1))[0]
    object.__setattr__(record, "input_member_ids", ("forged-member",))

    with pytest.raises(ContractError, match="flatten exact-equal"):
        api.compare_fragment_partition_records((record,), (record,))


def test_b1_tagged_union_constructors_enforce_empty_nonempty_and_change_invariants():
    api = _fragmentation()
    record = _records(_component_projection(member_count=1))[0]
    key = api.FragmentFamilyKey(
        stage=record.stage,
        base_slide_id=record.base_slide_id,
        base_component_id=record.base_component_id,
        round_number=record.round_number,
    )
    change = api.FragmentPartitionChange(
        kind="missing",
        key=key,
        reason="expected-family-missing",
        actual_signature_digest=None,
        expected_signature_digest=record.signature_digest,
        actual_fragments=(),
        expected_fragments=record.fragments,
        actual_index=None,
        expected_index=None,
    )
    with pytest.raises(ContractError, match="equal|changes"):
        api.MatchingFragmentPartitions(changes=(change,))
    with pytest.raises(ContractError, match="nonempty|changes"):
        api.StructuralReplanFragmentPartitions(changes=())
    with pytest.raises(ContractError, match="reason|missing"):
        replace(change, reason="family-record-changed")
    with pytest.raises(ContractError, match="index|missing"):
        replace(change, actual_index=0)


def test_b1_missing_and_extra_changes_reject_malformed_single_side_digests():
    api = _fragmentation()
    record = _records(_component_projection(member_count=1))[0]
    key = api.FragmentFamilyKey(
        stage=record.stage,
        base_slide_id=record.base_slide_id,
        base_component_id=record.base_component_id,
        round_number=record.round_number,
    )

    with pytest.raises(ContractError, match="sha256"):
        api.FragmentPartitionChange(
            kind="missing",
            key=key,
            reason="expected-family-missing",
            actual_signature_digest=None,
            expected_signature_digest="malformed",
            actual_fragments=(),
            expected_fragments=record.fragments,
            actual_index=None,
            expected_index=None,
        )
    with pytest.raises(ContractError, match="sha256"):
        api.FragmentPartitionChange(
            kind="extra",
            key=key,
            reason="unexpected-family-present",
            actual_signature_digest="malformed",
            expected_signature_digest=None,
            actual_fragments=record.fragments,
            expected_fragments=(),
            actual_index=None,
            expected_index=None,
        )


def test_record_constructor_and_comparator_reject_forged_semantic_signature():
    api = _fragmentation()
    record = _records(_component_projection(member_count=1))[0]
    forged_digest = "sha256:" + ("f" * 64)

    with pytest.raises(ContractError, match="signature"):
        replace(record, signature_digest=forged_digest)

    object.__setattr__(record, "signature_digest", forged_digest)
    with pytest.raises(ContractError, match="signature"):
        api.compare_fragment_partition_records((record,), (record,))


def test_record_envelope_and_comparator_reject_corrupted_fragment_mapping():
    api = _fragmentation()
    record = _records(_component_projection(member_count=1))[0]
    object.__setattr__(record.fragments[0], "semantic_key", "sem.wrong")

    with pytest.raises(ContractError, match="semantic_key"):
        record.__post_init__()
    with pytest.raises(ContractError, match="semantic_key"):
        api.FragmentPartitions(
            version=1,
            policy_ref=api.load_fragmentation_policy().policy_ref,
            families=(record,),
        )
    with pytest.raises(ContractError, match="semantic_key"):
        api.compare_fragment_partition_records((record,), (record,))


@pytest.mark.parametrize(
    "facts",
    [
        (("member_count", 1), ("text_chars", -1)),
        (("member_count", 1), ("text_chars", True)),
        (("text_chars", 400), ("member_count", 1)),
    ],
)
def test_classifier_revalidates_corrupted_member_weight_facts(facts):
    api = _fragmentation()
    projection = _item_projection((400, 400))
    object.__setattr__(projection.families[0].members[1], "weight_facts", facts)

    with pytest.raises(ContractError, match="weight|fact|integer"):
        api.expected_source_fragment_partition_records(
            projection,
            api.load_fragmentation_policy(),
        )


def test_classifier_revalidates_corrupted_member_kind():
    api = _fragmentation()
    projection = _component_projection(member_count=1)
    object.__setattr__(
        projection.families[0].members[0],
        "member_kind",
        "item",
    )

    with pytest.raises(ContractError, match="member|kind|fact"):
        api.expected_source_fragment_partition_records(
            projection,
            api.load_fragmentation_policy(),
        )


@pytest.mark.parametrize("mutation", ["duplicate", "unsorted"])
def test_classifier_revalidates_corrupted_projection_family_order_and_uniqueness(
    mutation,
):
    api = _fragmentation()
    projection = _component_projection(family_count=2, member_count=1)
    families = projection.families
    object.__setattr__(
        projection,
        "families",
        (families[0], families[0])
        if mutation == "duplicate"
        else tuple(reversed(families)),
    )

    with pytest.raises(ContractError, match="family|unique|sorted"):
        api.expected_source_fragment_partition_records(
            projection,
            api.load_fragmentation_policy(),
        )


def test_package_authority_constructors_reject_policy_ref_equality_spoof():
    api = _fragmentation()

    class PretendPolicyRef:
        id = "attacker-policy"
        digest = "sha256:" + ("f" * 64)

        def __eq__(self, other):
            return True

        def __ne__(self, other):
            return False

    spoof = PretendPolicyRef()
    with pytest.raises(ContractError, match="policy_ref|FragmentPolicyRef|type"):
        replace(api.load_fragmentation_policy(), policy_ref=spoof)
    with pytest.raises(ContractError, match="policy_ref|FragmentPolicyRef|type"):
        api.FragmentPartitions(
            version=1,
            policy_ref=spoof,
            families=(),
        )


def test_package_authority_constructors_reject_policy_ref_subclass_spoof():
    api = _fragmentation()

    class EqualAnything:
        def __eq__(self, other):
            return True

        def __ne__(self, other):
            return False

    class EvilPolicyRef(api.FragmentPolicyRef):
        def __post_init__(self):
            pass

    spoof = EvilPolicyRef(id=EqualAnything(), digest=EqualAnything())
    with pytest.raises(ContractError, match="policy_ref|FragmentPolicyRef|type"):
        replace(api.load_fragmentation_policy(), policy_ref=spoof)
    with pytest.raises(ContractError, match="policy_ref|FragmentPolicyRef|type"):
        api.FragmentPartitions(
            version=1,
            policy_ref=spoof,
            families=(),
        )


def test_ir_wire_mixed_type_unknown_keys_raise_path_bearing_contract_error():
    api = _fragmentation()
    wire = api.FragmentPartitions(
        version=1,
        policy_ref=api.load_fragmentation_policy().policy_ref,
        families=(),
    ).to_ir_dict()
    wire["unknown"] = "value"
    wire[1] = "mixed-key"

    with pytest.raises(ContractError, match=r"fragment_partitions.*key|key.*string"):
        api.FragmentPartitions.from_ir_dict(wire)


def test_fragmentation_import_graph_is_leaf():
    module = _fragmentation()
    source = inspect.getsource(module)
    tree = __import__("ast").parse(source)
    imported = {
        alias.name
        for node in __import__("ast").walk(tree)
        if isinstance(node, __import__("ast").Import)
        for alias in node.names
    }
    imported.update(
        node.module or ""
        for node in __import__("ast").walk(tree)
        if isinstance(node, __import__("ast").ImportFrom)
    )
    forbidden = {
        "kingdee_slide.ir",
        "kingdee_slide.editor",
        "kingdee_slide.scenarios",
        "kingdee_slide.pipeline",
        "kingdee_slide.renderer",
        "bs4",
        "playwright",
    }
    assert not {
        name
        for name in imported
        if any(name == item or name.startswith(item + ".") for item in forbidden)
    }
