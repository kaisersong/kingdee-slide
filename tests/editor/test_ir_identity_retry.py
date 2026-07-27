from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path

import pytest
import yaml

from kingdee_slide.errors import ContractError
from kingdee_slide.fragmentation import (
    FragmentPartitionRecord,
    FragmentPartitions,
    StructuralReplanFragmentPartitions,
    allocate_fragment_ordinals,
    compare_fragment_partition_records,
    derive_continuation_identity,
    fragment_partition_signature,
    load_fragmentation_policy,
)
from kingdee_slide.ir import (
    Component,
    KingdeeDeck,
    Slide,
    validate_structured_identity,
)
import kingdee_slide.pipeline as pipeline
from kingdee_slide.scenarios.standard.normalize import normalize_standard
from kingdee_slide.scenarios.standard.plan import plan_standard


ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "tests/fixtures/standard-identity-v1.yaml"


def identity_input() -> dict:
    raw = yaml.safe_load(FIXTURE.read_text(encoding="utf-8"))
    raw["sections"][0]["slides"][0]["components"][0]["data"]["items"] = raw[
        "sections"
    ][0]["slides"][0]["components"][0]["data"]["items"][:4]
    raw["sections"][1]["slides"][0]["components"] = raw["sections"][1][
        "slides"
    ][0]["components"][:3]
    return raw


def structured_deck() -> KingdeeDeck:
    return plan_standard(normalize_standard(identity_input()))


def source_trace_bytes(deck: KingdeeDeck) -> bytes:
    return json.dumps(
        [trace.to_dict() for trace in deck.source_trace],
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def record_for(deck: KingdeeDeck, stage: str, slide_id: str):
    assert deck.fragment_partitions is not None
    records = [
        record
        for record in deck.fragment_partitions.families
        if record.stage == stage and record.base_slide_id == slide_id
    ]
    assert len(records) == 1, f"missing exact {stage} record for {slide_id}"
    return records[0]


def test_structured_multi_component_retry_preserves_identity_and_records_lineage():
    deck = structured_deck()
    source_record = record_for(deck, "source-density", "slide-actions")
    before_trace = source_trace_bytes(deck)

    retried = pipeline._retry_layout(
        deck,
        {"slide-actions": {"browser_overflow"}},
        3,
    )

    assert retried is not None
    content = [
        slide
        for slide in retried.slides
        if slide.id == "slide-actions"
        or slide.id.startswith("slide-actions.retry-")
    ]
    assert [slide.id for slide in content] == [
        "slide-actions",
        "slide-actions.retry-r03-p02",
        "slide-actions.retry-r03-p03",
    ]
    assert [slide.semantic_key for slide in content] == [
        f"sem.{slide.id}" for slide in content
    ]
    assert [
        slide.components[0].id for slide in content
    ] == ["action-01", "action-02", "action-03"]
    assert source_trace_bytes(retried) == before_trace

    retry_record = record_for(retried, "layout-retry", "slide-actions")
    assert retry_record.round_number == 3
    assert retry_record.parent_signature_digest == source_record.signature_digest
    assert retry_record.input_member_ids == (
        "action-01",
        "action-02",
        "action-03",
    )
    assert retry_record.partitions == (
        ("action-01",),
        ("action-02",),
        ("action-03",),
    )
    assert tuple(
        fragment.slide_id for fragment in retry_record.fragments
    ) == tuple(slide.id for slide in content)


def test_structured_collection_retry_preserves_component_and_item_identity():
    deck = structured_deck()
    source_record = record_for(deck, "source-density", "slide-metrics")
    original = next(slide for slide in deck.slides if slide.id == "slide-metrics")
    original_items = original.components[0].data["items"]
    before_trace = source_trace_bytes(deck)

    retried = pipeline._retry_layout(
        deck,
        {
            "slide-metrics": {
                "browser_overflow",
                "text_paint_overflow",
            }
        },
        1,
    )

    assert retried is not None
    content = [
        slide
        for slide in retried.slides
        if slide.id == "slide-metrics"
        or slide.id.startswith("slide-metrics.retry-")
    ]
    assert [slide.id for slide in content] == [
        "slide-metrics",
        "slide-metrics.retry-r01-p02",
    ]
    assert [slide.semantic_key for slide in content] == [
        f"sem.{slide.id}" for slide in content
    ]
    assert [slide.components[0].id for slide in content] == [
        "component-metrics",
        "component-metrics.retry-r01-p02",
    ]
    emitted_items = [
        item
        for slide in content
        for item in slide.components[0].data["items"]
    ]
    assert emitted_items == original_items
    assert len({item["id"] for item in emitted_items}) == len(original_items)
    assert all(
        slide.source_refs == original.source_refs
        and slide.components[0].source_refs
        == original.components[0].source_refs
        for slide in content
    )
    assert source_trace_bytes(retried) == before_trace

    retry_record = record_for(retried, "layout-retry", "slide-metrics")
    assert retry_record.round_number == 1
    assert retry_record.parent_signature_digest == source_record.signature_digest
    assert retry_record.partitions == (
        ("metric-01", "metric-02"),
        ("metric-03", "metric-04"),
    )
    assert tuple(
        fragment.component_id for fragment in retry_record.fragments
    ) == (
        "component-metrics",
        "component-metrics.retry-r01-p02",
    )


def test_structured_retry_identity_does_not_depend_on_display_copy():
    first = structured_deck()
    second = structured_deck()
    object.__setattr__(
        second,
        "slides",
        tuple(
            replace(slide, title="完全不同的显示标题")
            if slide.id == "slide-actions"
            else slide
            for slide in second.slides
        ),
    )

    first_retry = pipeline._retry_layout(
        first,
        {"slide-actions": {"browser_overflow"}},
        3,
    )
    second_retry = pipeline._retry_layout(
        second,
        {"slide-actions": {"browser_overflow"}},
        3,
    )

    assert first_retry is not None and second_retry is not None
    first_record = record_for(first_retry, "layout-retry", "slide-actions")
    second_record = record_for(second_retry, "layout-retry", "slide-actions")
    assert first_record.signature_digest == second_record.signature_digest
    assert first_record.fragments == second_record.fragments


def test_structured_retry_revalidates_but_legacy_retry_does_not(monkeypatch):
    calls: list[str] = []

    def spy(deck: KingdeeDeck) -> None:
        calls.append(deck.deck_id)
        validate_structured_identity(deck)

    monkeypatch.setattr(
        pipeline,
        "validate_structured_identity",
        spy,
        raising=False,
    )
    structured = structured_deck()
    retried = pipeline._retry_layout(
        structured,
        {"slide-actions": {"browser_overflow"}},
        1,
    )
    assert retried is not None
    assert calls == ["deck-standard-v1", "deck-standard-v1"]

    calls.clear()
    legacy = KingdeeDeck(
        deck_id="legacy",
        scenario="standard",
        metadata={},
        slides=(
            Slide(
                id="slide-legacy",
                semantic_key="",
                role="content",
                title="旧稿",
                layout="stacked",
                components=(
                    Component(kind="statement", data={"text": "甲"}),
                    Component(kind="statement", data={"text": "乙"}),
                ),
            ),
        ),
    )
    legacy_retry = pipeline._retry_layout(
        legacy,
        {"slide-legacy": {"browser_overflow"}},
        1,
    )
    assert legacy_retry is not None
    assert calls == []
    assert [slide.id for slide in legacy_retry.slides] == [
        "slide-legacy",
        "slide-legacy-retry-02",
    ]


@pytest.mark.parametrize("target", ["slide-metrics", "slide-metrics.part-02"])
def test_structured_retry_rejects_density_split_family(target):
    raw = yaml.safe_load(FIXTURE.read_text(encoding="utf-8"))
    deck = plan_standard(normalize_standard(raw))

    with pytest.raises(ContractError, match="structured_retry_after_split"):
        pipeline._retry_layout(
            deck,
            {target: {"browser_overflow"}},
            1,
        )


def test_structured_retry_rejects_second_split_for_base_and_derived_targets():
    deck = structured_deck()
    retried = pipeline._retry_layout(
        deck,
        {"slide-metrics": {"browser_overflow"}},
        1,
    )
    assert retried is not None

    for target in ("slide-metrics", "slide-metrics.retry-r01-p02"):
        with pytest.raises(
            ContractError,
            match="structured_retry_after_split",
        ):
            pipeline._retry_layout(
                retried,
                {target: {"browser_overflow"}},
                2,
            )


@pytest.mark.parametrize("round_number", [True, 1.0, 0, -1, 4, 100])
def test_structured_retry_rejects_non_exact_round_before_mutation(
    round_number,
):
    deck = structured_deck()
    before = deck.to_dict()

    with pytest.raises(ContractError, match="round_number"):
        pipeline._retry_layout(
            deck,
            {"slide-actions": {"browser_overflow"}},
            round_number,
        )

    assert deck.to_dict() == before


def test_structured_retry_replays_current_envelope_before_reading_lineage():
    deck = structured_deck()
    source_record = record_for(deck, "source-density", "slide-actions")
    object.__delattr__(source_record, "fragments")

    with pytest.raises(ContractError, match="structured deck.*fragments"):
        pipeline._retry_layout(
            deck,
            {"slide-actions": {"browser_overflow"}},
            3,
        )


def test_structured_retry_terminal_probe_normalizes_malformed_dto():
    deck = structured_deck()
    source_record = record_for(deck, "source-density", "slide-actions")
    object.__delattr__(source_record, "fragments")

    with pytest.raises(ContractError, match="structured deck.*fragments"):
        pipeline._structured_retry_after_split_message(
            deck,
            {"slide-actions": {"browser_overflow"}},
        )


@pytest.mark.parametrize("global_target", [False, True])
def test_structured_retry_splits_every_selected_family_in_same_round(
    global_target,
):
    raw = identity_input()
    second_slide = deepcopy(raw["sections"][1]["slides"][0])
    second_slide["id"] = "slide-actions-two"
    second_slide["title"] = "第二组行动"
    for index, component in enumerate(
        second_slide["components"],
        start=1,
    ):
        component["id"] = f"action-two-{index:02d}"
    raw["sections"][1]["slides"].append(second_slide)
    deck = plan_standard(normalize_standard(raw))
    targets = (
        {pipeline.GLOBAL_RETRY_TARGET: {"browser_overflow"}}
        if global_target
        else {
            "slide-actions": {"browser_overflow"},
            "slide-actions-two": {"browser_overflow"},
        }
    )

    retried = pipeline._retry_layout(
        deck,
        targets,
        3,
    )

    assert retried is not None
    assert {
        record.base_slide_id
        for record in retried.fragment_partitions.families
        if record.stage == "layout-retry"
    }.issuperset({"slide-actions", "slide-actions-two"})
    assert [
        slide.id
        for slide in retried.slides
        if slide.id == "slide-actions-two"
        or slide.id.startswith("slide-actions-two.retry-")
    ] == [
        "slide-actions-two",
        "slide-actions-two.retry-r03-p02",
        "slide-actions-two.retry-r03-p03",
    ]


def test_structured_layout_retry_rejects_signed_emission_order_drift():
    deck = structured_deck()
    source_record = record_for(deck, "source-density", "slide-actions")
    reordered_members = (
        source_record.input_member_ids[1],
        source_record.input_member_ids[0],
        *source_record.input_member_ids[2:],
    )
    partitions = (reordered_members,)
    policy = load_fragmentation_policy()
    signature = fragment_partition_signature(
        policy_digest=policy.policy_ref.digest,
        stage=source_record.stage,
        family_kind=source_record.family_kind,
        base_slide_id=source_record.base_slide_id,
        base_component_id=source_record.base_component_id,
        operations=source_record.operations,
        round_number=source_record.round_number,
        parent_signature_digest=source_record.parent_signature_digest,
        partitions=partitions,
    )
    forged_record = FragmentPartitionRecord(
        stage=source_record.stage,
        family_kind=source_record.family_kind,
        base_slide_id=source_record.base_slide_id,
        base_component_id=source_record.base_component_id,
        operations=source_record.operations,
        round_number=source_record.round_number,
        parent_signature_digest=source_record.parent_signature_digest,
        input_member_ids=reordered_members,
        partitions=partitions,
        fragments=allocate_fragment_ordinals(
            policy_digest=policy.policy_ref.digest,
            stage=source_record.stage,
            family_kind=source_record.family_kind,
            base_slide_id=source_record.base_slide_id,
            base_component_id=source_record.base_component_id,
            operations=source_record.operations,
            round_number=source_record.round_number,
            parent_signature_digest=source_record.parent_signature_digest,
            partitions=partitions,
            signature_digest=signature,
        ),
        signature_digest=signature,
    )
    assert deck.fragment_partitions is not None
    object.__setattr__(
        deck,
        "fragment_partitions",
        FragmentPartitions(
            version=deck.fragment_partitions.version,
            policy_ref=deck.fragment_partitions.policy_ref,
            families=tuple(
                forged_record if record is source_record else record
                for record in deck.fragment_partitions.families
            ),
        ),
    )
    validate_structured_identity(deck)

    with pytest.raises(ContractError, match="emission"):
        pipeline._retry_layout(
            deck,
            {"slide-actions": {"occupancy_underuse"}},
            1,
        )


def test_structured_retry_rejects_derived_identity_collision_without_mutation():
    deck = structured_deck()
    collision = Slide(
        id="slide-actions.retry-r03-p02",
        semantic_key="sem.collision-holder",
        role="content",
        title="碰撞占位",
        components=(
            Component(
                id="collision-component",
                kind="statement",
                data={"text": "占位"},
            ),
        ),
    )
    object.__setattr__(deck, "slides", (*deck.slides, collision))
    before = deck.to_dict()

    with pytest.raises(ContractError, match="duplicate slide id"):
        pipeline._retry_layout(
            deck,
            {"slide-actions": {"browser_overflow"}},
            3,
        )

    assert deck.to_dict() == before


def test_structured_retry_rejects_slide_base_overflow_without_mutation():
    deck = structured_deck()
    source_record = record_for(deck, "source-density", "slide-actions")
    long_base = "s" * 47
    policy = load_fragmentation_policy()
    source_signature = fragment_partition_signature(
        policy_digest=policy.policy_ref.digest,
        stage="source-density",
        family_kind=source_record.family_kind,
        base_slide_id=long_base,
        base_component_id=None,
        operations=source_record.operations,
        round_number=None,
        parent_signature_digest=None,
        partitions=source_record.partitions,
    )
    source_fragments = allocate_fragment_ordinals(
        policy_digest=policy.policy_ref.digest,
        stage="source-density",
        family_kind=source_record.family_kind,
        base_slide_id=long_base,
        base_component_id=None,
        operations=source_record.operations,
        round_number=None,
        parent_signature_digest=None,
        partitions=source_record.partitions,
        signature_digest=source_signature,
    )
    long_record = FragmentPartitionRecord(
        stage="source-density",
        family_kind=source_record.family_kind,
        base_slide_id=long_base,
        base_component_id=None,
        operations=source_record.operations,
        round_number=None,
        parent_signature_digest=None,
        input_member_ids=source_record.input_member_ids,
        partitions=source_record.partitions,
        fragments=source_fragments,
        signature_digest=source_signature,
    )
    object.__setattr__(
        deck,
        "slides",
        tuple(
            replace(
                slide,
                id=long_base,
                semantic_key=f"sem.{long_base}",
            )
            if slide.id == "slide-actions"
            else slide
            for slide in deck.slides
        ),
    )
    assert deck.fragment_partitions is not None
    object.__setattr__(
        deck,
        "fragment_partitions",
        FragmentPartitions(
            version=1,
            policy_ref=deck.fragment_partitions.policy_ref,
            families=tuple(
                sorted(
                    (
                        long_record
                        if record is source_record
                        else record
                        for record in deck.fragment_partitions.families
                    ),
                    key=lambda record: (
                        record.stage,
                        record.base_slide_id,
                        record.base_component_id or "",
                        record.round_number or 0,
                    ),
                )
            ),
        ),
    )
    before = deck.to_dict()

    with pytest.raises(ContractError, match="exceeds capacity"):
        pipeline._retry_layout(
            deck,
            {long_base: {"browser_overflow"}},
            3,
        )

    assert deck.to_dict() == before


def test_retry_partition_comparison_is_stable_and_reports_structural_replan():
    original = structured_deck()
    same = structured_deck()
    original_retry = pipeline._retry_layout(
        original,
        {"slide-actions": {"browser_overflow"}},
        3,
    )
    same_retry = pipeline._retry_layout(
        same,
        {"slide-actions": {"browser_overflow"}},
        3,
    )
    assert original_retry is not None and same_retry is not None
    original_record = record_for(
        original_retry,
        "layout-retry",
        "slide-actions",
    )
    same_record = record_for(
        same_retry,
        "layout-retry",
        "slide-actions",
    )
    assert original_record == same_record

    raw = identity_input()
    components = raw["sections"][1]["slides"][0]["components"]
    raw["sections"][1]["slides"][0]["components"] = [
        components[1],
        components[0],
        components[2],
    ]
    reordered = plan_standard(normalize_standard(raw))
    reordered_trace = source_trace_bytes(reordered)
    reordered_retry = pipeline._retry_layout(
        reordered,
        {"slide-actions": {"browser_overflow"}},
        3,
    )
    assert reordered_retry is not None
    reordered_record = record_for(
        reordered_retry,
        "layout-retry",
        "slide-actions",
    )
    comparison = compare_fragment_partition_records(
        (original_record,),
        (reordered_record,),
    )

    assert isinstance(comparison, StructuralReplanFragmentPartitions)
    assert comparison.changes[0].reason == "family-record-changed"
    assert original_record.signature_digest != reordered_record.signature_digest
    assert original_record.fragments != reordered_record.fragments
    assert source_trace_bytes(reordered_retry) == reordered_trace

    inserted_raw = identity_input()
    inserted_raw["sections"][1]["slides"][0]["components"].insert(
        1,
        {
            "id": "action-inserted",
            "kind": "statement",
            "source_refs": ["source-summary"],
            "data": {"text": "插入行动"},
        },
    )
    inserted = plan_standard(normalize_standard(inserted_raw))
    inserted_retry = pipeline._retry_layout(
        inserted,
        {"slide-actions": {"browser_overflow"}},
        3,
    )
    assert inserted_retry is not None
    inserted_record = record_for(
        inserted_retry,
        "layout-retry",
        "slide-actions",
    )
    inserted_comparison = compare_fragment_partition_records(
        (original_record,),
        (inserted_record,),
    )
    assert isinstance(
        inserted_comparison,
        StructuralReplanFragmentPartitions,
    )
    assert inserted_record.input_member_ids == (
        "action-01",
        "action-inserted",
        "action-02",
        "action-03",
    )
    assert {
        member_id
        for fragment in inserted_record.fragments
        for member_id in fragment.member_ids
    } == set(inserted_record.input_member_ids)


def test_retry_identity_capacity_accepts_maximum_and_rejects_overflow():
    slide_base = "s" * 46
    component_base = "c" * 50

    assert derive_continuation_identity(
        slide_base,
        operation="retry-slide",
        ordinal=99,
        round_number=3,
    ) == f"{slide_base}.retry-r03-p99"
    assert derive_continuation_identity(
        component_base,
        operation="retry-component",
        ordinal=99,
        round_number=3,
    ) == f"{component_base}.retry-r03-p99"
    with pytest.raises(ContractError, match="ordinal"):
        derive_continuation_identity(
            slide_base,
            operation="retry-slide",
            ordinal=100,
            round_number=3,
        )
    with pytest.raises(ContractError, match="exceeds capacity"):
        derive_continuation_identity(
            f"{slide_base}s",
            operation="retry-slide",
            ordinal=2,
            round_number=3,
        )
    with pytest.raises(ContractError, match="exceeds capacity"):
        derive_continuation_identity(
            f"{component_base}c",
            operation="retry-component",
            ordinal=2,
            round_number=3,
        )
