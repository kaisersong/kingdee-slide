from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import re
from types import SimpleNamespace

import pytest
import yaml

from kingdee_slide.errors import ContractError
from kingdee_slide.fragmentation import (
    FragmentCandidateProjection,
    FragmentFamilyCandidate,
    FragmentMemberCandidate,
    FragmentPartitions,
    MatchingFragmentPartitions,
    StructuralReplanFragmentPartitions,
    compare_fragment_partition_records,
    expected_source_fragment_partition_records,
    load_fragmentation_policy,
)
from kingdee_slide.ir import KingdeeDeck, validate_structured_identity
from kingdee_slide.registry import ScenarioRegistry
from kingdee_slide.scenarios.standard import STANDARD_SCENARIO, build_deck
from kingdee_slide.scenarios.standard.normalize import (
    _standard_fragment_projection,
    normalize_standard,
)
from kingdee_slide.scenarios.standard.plan import plan_standard
from kingdee_slide.validation.ir import validate_deck_or_raise


ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "tests/fixtures/standard-identity-v1.yaml"
POLICY_DIGEST = (
    "sha256:013f38bd9467d7bdd6c51fe4a0e29aebb69bc2705a3f43cb8b5cf11a411650f1"
)


def identity_input() -> dict:
    return yaml.safe_load(FIXTURE.read_text(encoding="utf-8"))


def registered_standard():
    registry = ScenarioRegistry()
    return registry.register_from_manifest(
        STANDARD_SCENARIO,
        ROOT / "kingdee_slide/scenarios/standard/manifest.json",
    )


def one_collection_input(*texts: str) -> dict:
    raw = identity_input()
    raw["sections"] = [
        {
            "id": "section-density",
            "title": "密度",
            "slides": [
                {
                    "id": "slide-density",
                    "title": "密度边界",
                    "components": [
                        {
                            "id": "component-density",
                            "kind": "bullet-list",
                            "data": {
                                "items": [
                                    {"id": f"item-{index:02d}", "text": text}
                                    for index, text in enumerate(texts, start=1)
                                ]
                            },
                        }
                    ],
                }
            ],
        }
    ]
    raw["source_trace"] = [
        {
            "id": "source-density",
            "field_path": "sections[0].slides[0]",
            "source_excerpt": "density",
        }
    ]
    return raw


def comparison_input() -> dict:
    raw = identity_input()
    raw["sections"][0]["slides"][0]["components"] = [
        {
            "id": "component-comparison",
            "kind": "comparison",
            "data": {
                "left": {
                    "title": "当前",
                    "text": "保留核心能力",
                },
                "right": {
                    "title": "目标",
                    "text": "提升规模复制",
                },
            },
            "source_refs": ["source-summary"],
        }
    ]
    return raw


def record_for(model, slide_id: str):
    records = expected_source_fragment_partition_records(
        model.fragment_projection,
        load_fragmentation_policy(),
    )
    return next(record for record in records if record.base_slide_id == slide_id)


def test_standard_identity_fixture_normalizes_plans_and_round_trips_exact_authority():
    raw = identity_input()
    model = normalize_standard(raw)

    assert model.identity_version == 1
    assert model.deck_id == "deck-standard-v1"
    assert isinstance(model.fragment_projection, FragmentCandidateProjection)
    assert model.metadata["deck_id"] == "deck-standard-v1"
    assert [section.id for section in model.sections] == [
        "section-results",
        "section-actions",
    ]
    assert [slide.id for section in model.sections for slide in section.slides] == [
        "slide-metrics",
        "slide-actions",
    ]

    expected_records = expected_source_fragment_partition_records(
        model.fragment_projection,
        load_fragmentation_policy(),
    )
    deck = plan_standard(model)
    built = build_deck(raw)

    assert deck == built
    assert deck.identity_version == 1
    assert deck.fragment_partitions == FragmentPartitions(
        version=1,
        policy_ref=load_fragmentation_policy().policy_ref,
        families=expected_records,
    )
    assert deck.fragment_partitions.policy_ref.digest == POLICY_DIGEST
    assert [
        (record.base_slide_id, record.signature_digest)
        for record in deck.fragment_partitions.families
    ] == [
        (
            "slide-actions",
            "sha256:da03dad9d11b01fdecbd602fa1c43d1002df652ce72789ced8df1d90f594d561",
        ),
        (
            "slide-metrics",
            "sha256:edfb8610b3fd3c902b49dff0c084a30e6a19e880140fdbbebcc1078ceaaee38a",
        ),
    ]
    assert KingdeeDeck.from_dict(deck.to_dict()) == deck
    validate_structured_identity(deck)

    by_id = {slide.id: slide for slide in deck.slides}
    assert {
        "sys.cover",
        "sys.agenda",
        "section-results",
        "slide-metrics",
        "slide-metrics.part-02",
        "section-actions",
        "slide-actions",
        "slide-actions.part-02",
        "sys.closing",
    } == set(by_id)
    assert all(slide.semantic_key == f"sem.{slide.id}" for slide in deck.slides)
    assert by_id["slide-metrics"].components[0].id == "component-metrics"
    assert by_id["slide-metrics.part-02"].components[0].id == (
        "component-metrics.part-02"
    )
    assert [
        item["id"]
        for slide_id in ("slide-metrics", "slide-metrics.part-02")
        for item in by_id[slide_id].components[0].data["items"]
    ] == [f"metric-{index:02d}" for index in range(1, 8)]
    assert by_id["slide-actions"].components[-1].id == "action-06"
    assert by_id["slide-actions.part-02"].components[0].id == "action-07"
    assert deck.source_trace == model.source_trace
    assert all(
        slide.source_refs == ("source-summary",)
        for slide in deck.slides
        if slide.role == "content"
    )
    assert all(
        component.source_refs == ("source-summary",)
        for slide in deck.slides
        if slide.role == "content"
        for component in slide.components
    )


@pytest.mark.parametrize(
    "mutate",
    [
        lambda projection: object.__setattr__(projection, "version", True),
        lambda projection: object.__setattr__(projection, "version", 1.0),
        lambda projection: object.__setattr__(
            projection.families[0].members[0],
            "weight_facts",
            (("member_count", True),),
        ),
        lambda projection: object.__setattr__(
            projection.families[0].members[0],
            "weight_facts",
            (("member_count", 1.0),),
        ),
    ],
)
def test_standard_planner_replays_stored_projection_exact_types(mutate):
    model = normalize_standard(identity_input())
    mutate(model.fragment_projection)

    with pytest.raises(ContractError, match="projection|weight fact"):
        plan_standard(model)


@pytest.mark.parametrize(
    ("mutate", "field"),
    [
        (
            lambda projection: object.__delattr__(projection, "families"),
            "families",
        ),
        (
            lambda projection: object.__delattr__(projection, "scenario"),
            "scenario",
        ),
        (
            lambda projection: object.__delattr__(
                projection.families[0], "members"
            ),
            "members",
        ),
        (
            lambda projection: object.__delattr__(
                projection.families[0], "family_kind"
            ),
            "family_kind",
        ),
        (
            lambda projection: object.__delattr__(
                projection.families[0].members[0], "weight_facts"
            ),
            "weight_facts",
        ),
        (
            lambda projection: object.__delattr__(
                projection.families[0].members[0], "member_id"
            ),
            "member_id",
        ),
    ],
)
def test_standard_planner_wraps_missing_stored_projection_fields(
    mutate,
    field,
):
    model = normalize_standard(identity_input())
    mutate(model.fragment_projection)

    with pytest.raises(
        ContractError,
        match=rf"stored projection.*{field}",
    ):
        plan_standard(model)


@pytest.mark.parametrize(
    "mutate",
    [
        lambda deck: object.__setattr__(deck, "identity_version", True),
        lambda deck: object.__setattr__(deck, "identity_version", 1.0),
        lambda deck: object.__setattr__(deck.fragment_partitions, "version", True),
        lambda deck: object.__setattr__(deck.fragment_partitions, "version", 1.0),
        lambda deck: object.__setattr__(
            deck.fragment_partitions.families[0].fragments[0], "ordinal", True
        ),
        lambda deck: object.__setattr__(
            deck.fragment_partitions.families[0].fragments[0], "ordinal", 1.0
        ),
    ],
)
def test_shared_structured_validator_replays_deck_exact_types(mutate):
    deck = plan_standard(normalize_standard(identity_input()))
    mutate(deck)

    with pytest.raises(ContractError):
        validate_structured_identity(deck)


@pytest.mark.parametrize(
    "mutate",
    [
        lambda envelope: object.__setattr__(
            envelope, "families", list(envelope.families)
        ),
        lambda envelope: object.__setattr__(
            envelope.families[0],
            "operations",
            list(envelope.families[0].operations),
        ),
        lambda envelope: object.__setattr__(
            envelope.families[0],
            "input_member_ids",
            list(envelope.families[0].input_member_ids),
        ),
        lambda envelope: object.__setattr__(
            envelope.families[0],
            "partitions",
            list(envelope.families[0].partitions),
        ),
        lambda envelope: object.__setattr__(
            envelope.families[0],
            "partitions",
            (
                list(envelope.families[0].partitions[0]),
                *envelope.families[0].partitions[1:],
            ),
        ),
        lambda envelope: object.__setattr__(
            envelope.families[0],
            "fragments",
            list(envelope.families[0].fragments),
        ),
        lambda envelope: object.__setattr__(
            envelope.families[0].fragments[0],
            "member_ids",
            list(envelope.families[0].fragments[0].member_ids),
        ),
    ],
)
def test_shared_structured_validator_rejects_mutable_envelope_collections(
    mutate,
):
    deck = plan_standard(normalize_standard(identity_input()))
    mutate(deck.fragment_partitions)

    with pytest.raises(ContractError, match="tuple|fragment"):
        validate_structured_identity(deck)


@pytest.mark.parametrize(
    "mutate",
    [
        lambda envelope: object.__setattr__(
            envelope,
            "policy_ref",
            SimpleNamespace(
                id=envelope.policy_ref.id,
                digest=envelope.policy_ref.digest,
            ),
        ),
        lambda envelope: object.__setattr__(
            envelope,
            "families",
            (
                SimpleNamespace(**vars(envelope.families[0])),
                *envelope.families[1:],
            ),
        ),
        lambda envelope: object.__setattr__(
            envelope.families[0],
            "fragments",
            (
                SimpleNamespace(**vars(envelope.families[0].fragments[0])),
                *envelope.families[0].fragments[1:],
            ),
        ),
    ],
)
def test_shared_structured_validator_rejects_envelope_duck_dtos(mutate):
    deck = plan_standard(normalize_standard(identity_input()))
    mutate(deck.fragment_partitions)

    with pytest.raises(ContractError, match="Fragment"):
        validate_structured_identity(deck)


@pytest.mark.parametrize(
    ("mutate", "field"),
    [
        (
            lambda deck: object.__delattr__(deck, "fragment_partitions"),
            "FragmentPartitions",
        ),
        (
            lambda deck: object.__delattr__(
                deck.fragment_partitions, "families"
            ),
            "families",
        ),
        (
            lambda deck: object.__delattr__(
                deck.fragment_partitions.policy_ref, "digest"
            ),
            "digest",
        ),
        (
            lambda deck: object.__delattr__(
                deck.fragment_partitions.families[0], "stage"
            ),
            "stage",
        ),
        (
            lambda deck: object.__delattr__(
                deck.fragment_partitions.families[0], "fragments"
            ),
            "fragments",
        ),
        (
            lambda deck: object.__delattr__(
                deck.fragment_partitions.families[0].fragments[0],
                "ordinal",
            ),
            "ordinal",
        ),
        (
            lambda deck: object.__delattr__(
                deck.fragment_partitions.families[0].fragments[0],
                "member_ids",
            ),
            "member_ids",
        ),
    ],
)
def test_shared_structured_validator_wraps_missing_envelope_fields(
    mutate,
    field,
):
    deck = plan_standard(normalize_standard(identity_input()))
    mutate(deck)

    with pytest.raises(
        ContractError,
        match=rf"(structured deck|identity_version).*{field}",
    ):
        validate_structured_identity(deck)


@pytest.mark.parametrize(
    "identity_version",
    [None, False, 0, 2, "1"],
)
@pytest.mark.parametrize("boundary", ["scenario", "validated-deck"])
def test_standard_policy_rejects_structured_envelope_capability_residue(
    identity_version,
    boundary,
):
    model = normalize_standard(identity_input())
    deck = plan_standard(model)
    object.__setattr__(deck, "identity_version", identity_version)

    with pytest.raises(ContractError, match="identity_version"):
        if boundary == "scenario":
            STANDARD_SCENARIO.validate(model, deck)
        else:
            validate_deck_or_raise(
                deck,
                scenario=STANDARD_SCENARIO,
                model=model,
            )


@pytest.mark.parametrize("boundary", ["scenario", "validated-deck"])
def test_standard_policy_rejects_structured_capability_and_envelope_deletion(
    boundary,
):
    model = normalize_standard(identity_input())
    deck = plan_standard(model)
    object.__setattr__(deck, "identity_version", None)
    object.__setattr__(deck, "fragment_partitions", None)

    with pytest.raises(
        ContractError,
        match="structured standard model requires identity_version=1 deck",
    ):
        if boundary == "scenario":
            STANDARD_SCENARIO.validate(model, deck)
        else:
            validate_deck_or_raise(
                deck,
                scenario=STANDARD_SCENARIO,
                model=model,
            )


def test_comparison_left_right_normalizes_and_builds_as_multi_component_family():
    raw = comparison_input()

    model = normalize_standard(raw)
    family = next(
        family
        for family in model.fragment_projection.families
        if family.base_slide_id == "slide-metrics"
    )
    assert family.family_kind == "multi-component"
    assert family.base_component_id is None
    assert tuple(member.member_id for member in family.members) == (
        "component-comparison",
    )

    deck = build_deck(raw)
    content = next(slide for slide in deck.slides if slide.id == "slide-metrics")
    record = next(
        record
        for record in deck.fragment_partitions.families
        if record.base_slide_id == "slide-metrics"
    )
    assert content.components[0].id == "component-comparison"
    assert content.components[0].data["left"]["title"] == "当前"
    assert record.family_kind == "multi-component"
    assert record.partitions == (("component-comparison",),)


def test_comparison_malformed_present_items_is_rejected_by_schema_and_raw_gate():
    raw = comparison_input()
    raw["sections"][0]["slides"][0]["components"][0]["data"] = {
        "items": "not-an-array"
    }

    with pytest.raises(ContractError, match="items"):
        registered_standard().validate_input(raw)
    with pytest.raises(
        ContractError,
        match=re.escape(
            "$.sections[0].slides[0].components[0].data.items"
        ),
    ):
        normalize_standard(raw)


@pytest.mark.parametrize(
    "identity",
    [
        None,
        {},
        {"version": 0},
        {"version": 2},
        {"version": True},
        {"version": 1, "future": True},
        [],
        "v1",
    ],
)
def test_registry_direct_and_build_share_closed_identity_negative_matrix(identity):
    raw = identity_input()
    raw["identity"] = identity
    registered = registered_standard()

    for entry in (
        lambda: registered.validate_input(raw),
        lambda: normalize_standard(raw),
        lambda: build_deck(raw),
    ):
        with pytest.raises(ContractError):
            entry()


@pytest.mark.parametrize(
    ("mutator", "path"),
    [
        (lambda raw: raw["metadata"].pop("deck_id"), "$.metadata.deck_id"),
        (lambda raw: raw["sections"][0].pop("id"), "$.sections[0].id"),
        (
            lambda raw: raw["sections"][0]["slides"][0].pop("id"),
            "$.sections[0].slides[0].id",
        ),
        (
            lambda raw: raw["sections"][0]["slides"][0]["components"][0].pop("id"),
            "$.sections[0].slides[0].components[0].id",
        ),
        (
            lambda raw: raw["sections"][0]["slides"][0]["components"][0]["data"][
                "items"
            ][0].pop("id"),
            "$.sections[0].slides[0].components[0].data.items[0].id",
        ),
        (
            lambda raw: raw["source_trace"][0].pop("id"),
            "$.source_trace[0].id",
        ),
    ],
)
def test_standard_v1_missing_seed_reports_exact_raw_path(mutator, path):
    raw = identity_input()
    mutator(raw)

    with pytest.raises(ContractError, match=re.escape(path)):
        normalize_standard(raw)


def test_v1_raw_validation_precedes_legacy_normalization_and_ir_coercion(
    monkeypatch,
):
    import kingdee_slide.scenarios.standard.normalize as normalize_module

    raw = identity_input()
    raw["sections"][0]["slides"][0]["components"][0].pop("id")

    def forbidden(*args, **kwargs):
        raise AssertionError("legacy normalization/coercion ran before raw v1 gate")

    monkeypatch.setattr(normalize_module, "normalize_classification", forbidden)
    monkeypatch.setattr(normalize_module, "resolve_brand", forbidden)
    monkeypatch.setattr(normalize_module.Component, "from_dict", forbidden)
    monkeypatch.setattr(normalize_module.SourceTrace, "from_dict", forbidden)

    with pytest.raises(
        ContractError,
        match=re.escape("$.sections[0].slides[0].components[0].id"),
    ):
        normalize_standard(raw)


@pytest.mark.parametrize(
    ("kind", "field", "items"),
    [
        ("metrics", "items", [{"label": "收入", "value": "1"}]),
        (
            "bar-chart",
            "items",
            [{"label": "一", "value": 1}, {"label": "二", "value": 2}],
        ),
        (
            "donut-chart",
            "items",
            [{"label": "一", "value": 1}, {"label": "二", "value": 2}],
        ),
        (
            "process",
            "steps",
            [{"title": "第一步", "text": "执行"}],
        ),
    ],
)
def test_standard_v1_collection_item_kinds_require_id_at_exact_path(
    kind, field, items
):
    raw = identity_input()
    component = raw["sections"][0]["slides"][0]["components"][0]
    component.update(
        {
            "id": f"component-{kind}",
            "kind": kind,
            "data": {field: items},
        }
    )
    if kind in {"bar-chart", "donut-chart"}:
        component["source_refs"] = ["source-summary"]
    path = f"$.sections[0].slides[0].components[0].data.{field}[0].id"

    with pytest.raises(ContractError, match=re.escape(path)):
        normalize_standard(raw)


@pytest.mark.parametrize(
    ("seed", "error"),
    [
        ("sys.user", "reserved"),
        ("sem.user", "reserved"),
        ("cmp.user", "reserved"),
        ("user.part-02", "reserved"),
        ("user.retry-r01-p02", "reserved"),
        ("UPPER", "stable"),
        ("a" * 33, "32"),
    ],
)
def test_standard_v1_rejects_invalid_reserved_and_derived_user_seed(seed, error):
    raw = identity_input()
    raw["sections"][0]["id"] = seed

    with pytest.raises(ContractError, match=error):
        normalize_standard(raw)


@pytest.mark.parametrize(
    "mutator",
    [
        lambda raw: raw["metadata"].pop("deck_id"),
        lambda raw: raw["sections"][0].update({"id": "UPPER"}),
        lambda raw: raw["sections"][0].update({"id": "sys.reserved"}),
        lambda raw: raw["sections"][0].update({"id": "user.part-02"}),
        lambda raw: raw["sections"][1].update(
            {"id": raw["sections"][0]["id"]}
        ),
        lambda raw: raw["source_trace"][0].update(
            {"id": raw["sections"][0]["id"]}
        ),
        lambda raw: raw["source_trace"][0].pop("id"),
        lambda raw: raw["sections"][0]["slides"][0]["components"][0].update(
            {
                "id": "component-table",
                "kind": "simple-table",
                "data": {"columns": ["列"], "rows": [["值"]]},
            }
        ),
    ],
)
def test_registered_proxy_direct_and_build_share_seed_negative_matrix(mutator):
    raw = identity_input()
    mutator(raw)
    registered = registered_standard()

    for entry in (
        lambda: registered.normalize(raw),
        lambda: normalize_standard(raw),
        lambda: build_deck(raw),
    ):
        with pytest.raises(ContractError):
            entry()


@pytest.mark.parametrize(
    ("owner_path", "owner"),
    [
        ("$.sections[0].id", lambda raw: raw["sections"][0]["id"]),
        (
            "$.sections[0].slides[0].id",
            lambda raw: raw["sections"][0]["slides"][0]["id"],
        ),
        (
            "$.sections[0].slides[0].components[0].id",
            lambda raw: raw["sections"][0]["slides"][0]["components"][0]["id"],
        ),
        (
            "$.sections[0].slides[0].components[0].data.items[0].id",
            lambda raw: raw["sections"][0]["slides"][0]["components"][0]["data"][
                "items"
            ][0]["id"],
        ),
    ],
)
def test_source_identity_cross_layer_collision_reports_both_raw_paths(
    owner_path, owner
):
    raw = identity_input()
    raw["source_trace"][0]["id"] = owner(raw)

    with pytest.raises(ContractError) as caught:
        normalize_standard(raw)

    message = str(caught.value)
    assert owner_path in message
    assert "$.source_trace[0].id" in message


def test_same_layer_duplicate_seed_reports_first_and_current_raw_paths():
    raw = identity_input()
    raw["sections"][1]["id"] = raw["sections"][0]["id"]

    with pytest.raises(ContractError) as caught:
        normalize_standard(raw)

    message = str(caught.value)
    assert "$.sections[0].id" in message
    assert "$.sections[1].id" in message


@pytest.mark.parametrize(
    ("source_id", "error"),
    [
        ("sys.source", "reserved"),
        ("sem.source", "reserved"),
        ("source.part-02", "reserved"),
        ("Source", "stable"),
    ],
)
def test_source_invalid_or_reserved_identity_reports_exact_raw_path(
    source_id, error
):
    raw = identity_input()
    raw["source_trace"][0]["id"] = source_id

    with pytest.raises(ContractError) as caught:
        normalize_standard(raw)

    message = str(caught.value)
    assert "$.source_trace[0].id" in message
    assert error in message


def test_standard_v1_simple_table_is_closed_rejection_but_legacy_is_unchanged():
    raw = identity_input()
    component = raw["sections"][0]["slides"][0]["components"][0]
    component.update(
        {
            "id": "component-table",
            "kind": "simple-table",
            "data": {"columns": ["列"], "rows": [["值"]]},
        }
    )

    with pytest.raises(ContractError, match=r"simple-table.*structured|structured.*simple-table"):
        normalize_standard(raw)

    raw.pop("identity")
    legacy = build_deck(raw)
    assert legacy.identity_version is None
    assert legacy.fragment_partitions is None
    assert any(
        component.kind == "simple-table"
        for slide in legacy.slides
        for component in slide.components
    )


def test_standard_adapter_uses_exact_unicode_text_char_algorithm():
    vectors = ("中文", "😀", "e\u0301", "a\r\nb\rc\n", " a\t ")
    model = normalize_standard(one_collection_input(*vectors))
    family = model.fragment_projection.families[0]

    assert [dict(member.weight_facts)["text_chars"] for member in family.members] == [
        2,
        1,
        1,
        6,
        4,
    ]


def test_below_boundary_display_change_preserves_facts_partitions_signature_and_mapping():
    before = normalize_standard(one_collection_input("甲" * 299, "乙" * 300))
    after = normalize_standard(one_collection_input("丙" * 299, "丁" * 300))
    before_record = record_for(before, "slide-density")
    after_record = record_for(after, "slide-density")

    assert tuple(
        member.member_id for member in before.fragment_projection.families[0].members
    ) == tuple(
        member.member_id for member in after.fragment_projection.families[0].members
    )
    assert before.fragment_projection.families[0].members == (
        after.fragment_projection.families[0].members
    )
    assert before_record.partitions == after_record.partitions
    assert before_record.signature_digest == after_record.signature_digest
    assert before_record.fragments == after_record.fragments
    assert isinstance(
        compare_fragment_partition_records((before_record,), (after_record,)),
        MatchingFragmentPartitions,
    )


def test_crossing_boundary_changes_only_typed_facts_and_structural_mapping():
    before = normalize_standard(one_collection_input("甲" * 599, "乙"))
    after = normalize_standard(one_collection_input("甲" * 600, "乙"))
    before_record = record_for(before, "slide-density")
    after_record = record_for(after, "slide-density")

    assert [
        member.member_id for member in before.fragment_projection.families[0].members
    ] == [
        member.member_id for member in after.fragment_projection.families[0].members
    ]
    assert before.fragment_projection.families[0].members != (
        after.fragment_projection.families[0].members
    )
    assert before_record.partitions == (("item-01", "item-02"),)
    assert after_record.partitions == (("item-01",), ("item-02",))
    assert before_record.signature_digest != after_record.signature_digest
    assert before_record.fragments != after_record.fragments
    comparison = compare_fragment_partition_records(
        (before_record,),
        (after_record,),
    )
    assert isinstance(comparison, StructuralReplanFragmentPartitions)
    assert [(change.kind, change.reason) for change in comparison.changes] == [
        ("changed", "family-record-changed")
    ]
    assert comparison.changes[0].actual_fragments == before_record.fragments
    assert comparison.changes[0].expected_fragments == after_record.fragments


def test_split_family_is_stable_across_slide_reorder_and_unrelated_insert():
    original_raw = identity_input()
    reordered_raw = identity_input()
    reordered_raw["sections"].reverse()
    inserted_raw = identity_input()
    inserted_raw["sections"][0]["slides"].insert(
        0,
        {
            "id": "slide-unrelated",
            "title": "不相关页面",
            "components": [
                {
                    "id": "component-unrelated",
                    "kind": "statement",
                    "data": {"text": "不改变指标 family"},
                }
            ],
        },
    )

    records = [
        record_for(normalize_standard(raw), "slide-metrics")
        for raw in (original_raw, reordered_raw, inserted_raw)
    ]
    assert records[0] == records[1] == records[2]
    for raw in (original_raw, reordered_raw, inserted_raw):
        deck = build_deck(raw)
        ids = [slide.id for slide in deck.slides]
        assert "slide-metrics" in ids
        assert "slide-metrics.part-02" in ids
        metric_items = [
            item["id"]
            for slide in deck.slides
            if slide.id in {"slide-metrics", "slide-metrics.part-02"}
            for item in slide.components[0].data["items"]
        ]
        assert metric_items == [f"metric-{index:02d}" for index in range(1, 8)]
        assert deck.source_trace == normalize_standard(raw).source_trace


def test_planner_rejects_missing_or_extra_classifier_records_before_emission(
    monkeypatch,
):
    model = normalize_standard(identity_input())
    records = expected_source_fragment_partition_records(
        model.fragment_projection,
        load_fragmentation_policy(),
    )

    monkeypatch.setattr(
        "kingdee_slide.scenarios.standard.plan.expected_source_fragment_partition_records",
        lambda projection, policy: records[:-1],
    )
    with pytest.raises(ContractError, match="fragment"):
        plan_standard(model)

    extra_projection = FragmentCandidateProjection(
        version=1,
        scenario="standard",
        families=tuple(
            sorted(
                (
                    *model.fragment_projection.families,
                    FragmentFamilyCandidate(
                        family_key="zz-ghost",
                        family_kind="multi-component",
                        base_slide_id="zz-ghost",
                        base_component_id=None,
                        members=(
                            FragmentMemberCandidate(
                                member_id="zz-ghost-component",
                                member_kind="component",
                                weight_facts=(("member_count", 1),),
                            ),
                        ),
                    ),
                ),
                key=lambda family: family.family_key,
            )
        ),
    )
    individually_valid_extra_records = expected_source_fragment_partition_records(
        extra_projection,
        load_fragmentation_policy(),
    )
    monkeypatch.setattr(
        "kingdee_slide.scenarios.standard.plan.expected_source_fragment_partition_records",
        lambda projection, policy: individually_valid_extra_records,
    )
    with pytest.raises(ContractError, match="fragment"):
        plan_standard(model)


def test_planner_rejects_tampered_classifier_record_before_emission(monkeypatch):
    model = normalize_standard(identity_input())
    records = expected_source_fragment_partition_records(
        model.fragment_projection,
        load_fragmentation_policy(),
    )
    object.__setattr__(records[0], "signature_digest", "sha256:" + "0" * 64)
    monkeypatch.setattr(
        "kingdee_slide.scenarios.standard.plan.expected_source_fragment_partition_records",
        lambda projection, policy: records,
    )

    with pytest.raises(ContractError, match="signature|fragment"):
        plan_standard(model)


def test_structured_planner_and_policy_validate_identity_but_legacy_does_not(
    monkeypatch,
):
    import kingdee_slide.scenarios.standard.plan as plan_module
    import kingdee_slide.scenarios.standard.policy as policy_module

    plan_calls = []
    policy_calls = []
    real_validator = validate_structured_identity

    def plan_spy(deck):
        plan_calls.append(deck.identity_version)
        return real_validator(deck)

    def policy_spy(deck):
        policy_calls.append(deck.identity_version)
        return real_validator(deck)

    monkeypatch.setattr(plan_module, "validate_structured_identity", plan_spy)
    monkeypatch.setattr(policy_module, "validate_structured_identity", policy_spy)

    structured_model = normalize_standard(identity_input())
    structured_deck = plan_standard(structured_model)
    STANDARD_SCENARIO.validate(structured_model, structured_deck)

    legacy_raw = identity_input()
    legacy_raw.pop("identity")
    legacy_model = normalize_standard(legacy_raw)
    legacy_deck = plan_standard(legacy_model)
    STANDARD_SCENARIO.validate(legacy_model, legacy_deck)

    assert plan_calls == [1]
    assert policy_calls == [1]


def test_structured_planner_never_calls_legacy_splitter(monkeypatch):
    import kingdee_slide.scenarios.standard.plan as plan_module

    model = normalize_standard(identity_input())

    def forbidden(*args, **kwargs):
        raise AssertionError("structured planner called legacy splitter")

    monkeypatch.setattr(plan_module, "_split_spec", forbidden)
    deck = plan_standard(model)

    assert deck.identity_version == 1
    assert deck.fragment_partitions is not None


@pytest.mark.parametrize("identity_version", [None, 2, True, 1.0])
def test_structured_planner_rejects_invalid_capability_or_structured_residue(
    identity_version,
):
    model = normalize_standard(identity_input())

    with pytest.raises(ContractError, match="identity|structured|capability"):
        plan_standard(replace(model, identity_version=identity_version))


def test_structured_planner_rebuilds_current_projection_before_emission():
    model = normalize_standard(one_collection_input("甲" * 599, "乙"))
    component = model.sections[0].slides[0].components[0]
    component.data["items"][0]["text"] = "甲" * 600

    with pytest.raises(ContractError, match="projection|fragment|drift"):
        plan_standard(model)


def test_structured_planner_consumes_rebuilt_projection_as_authority(monkeypatch):
    import kingdee_slide.scenarios.standard.plan as plan_module

    model = normalize_standard(identity_input())
    received = []
    real_classifier = plan_module.expected_source_fragment_partition_records

    def capture(projection, policy):
        received.append(projection)
        return real_classifier(projection, policy)

    monkeypatch.setattr(
        plan_module,
        "expected_source_fragment_partition_records",
        capture,
    )

    plan_standard(model)

    assert received == [model.fragment_projection]
    assert received[0] is not model.fragment_projection


def test_structured_planner_rejects_forged_projection_weight_facts():
    model = normalize_standard(identity_input())
    family = next(
        family
        for family in model.fragment_projection.families
        if family.family_kind == "single-collection"
    )
    member = family.members[0]
    object.__setattr__(
        member,
        "weight_facts",
        (("member_count", 1), ("text_chars", 999)),
    )

    with pytest.raises(ContractError, match="projection|fragment|drift"):
        plan_standard(model)


def test_structured_planner_revalidates_current_statement_payload():
    raw = identity_input()
    raw["sections"] = [
        {
            "id": "section-statement",
            "title": "结论",
            "slides": [
                {
                    "id": "slide-statement",
                    "title": "结论",
                    "components": [
                        {
                            "id": "component-statement",
                            "kind": "statement",
                            "data": {"text": "可验证结论"},
                        }
                    ],
                }
            ],
        }
    ]
    raw["source_trace"] = [
        {
            "id": "source-statement",
            "field_path": "sections[0].slides[0]",
            "source_excerpt": "结论",
        }
    ]
    model = normalize_standard(raw)
    model.sections[0].slides[0].components[0].data["text"] = None

    with pytest.raises(ContractError, match="statement.text|non-empty"):
        plan_standard(model)


def test_structured_planner_rejects_deleted_current_item_id_as_contract_error():
    model = normalize_standard(one_collection_input("要点"))
    model.sections[0].slides[0].components[0].data["items"][0].pop("id")

    with pytest.raises(ContractError, match="identity|id|fragment"):
        plan_standard(model)


@pytest.mark.parametrize(
    ("kind", "data"),
    [
        ("bullet-list", {}),
        ("info-cards", {"items": []}),
        ("metrics", {}),
        ("bar-chart", {"items": []}),
        ("donut-chart", {"items": []}),
        ("process", {}),
        ("timeline", {"items": []}),
        ("matrix", {}),
        ("icon-grid", {"items": []}),
        ("icon-feature-list", {}),
    ],
)
def test_v1_non_comparison_collections_are_closed_nonempty_across_entrypoints(
    kind, data
):
    raw = identity_input()
    component = raw["sections"][0]["slides"][0]["components"][0]
    component.update({"id": f"component-{kind}", "kind": kind, "data": data})
    if kind in {"bar-chart", "donut-chart"}:
        component["source_refs"] = ["source-summary"]

    for entry in (
        lambda: registered_standard().validate_input(raw),
        lambda: normalize_standard(raw),
        lambda: build_deck(raw),
    ):
        with pytest.raises(ContractError, match="items|steps|array|required"):
            entry()


@pytest.mark.parametrize(
    "data",
    [
        {},
        {"items": []},
        {"left": {"title": "当前"}, "right": {"title": "目标", "text": "目标"}},
        {
            "items": [{"id": "comparison-item", "title": "项目", "text": "说明"}],
            "left": {"title": "当前", "text": "当前"},
            "right": {"title": "目标", "text": "目标"},
        },
    ],
)
def test_v1_comparison_accepts_only_nonempty_items_or_complete_left_right(data):
    raw = comparison_input()
    raw["sections"][0]["slides"][0]["components"][0]["data"] = data

    for entry in (
        lambda: registered_standard().validate_input(raw),
        lambda: normalize_standard(raw),
        lambda: build_deck(raw),
    ):
        with pytest.raises(ContractError, match="comparison|items|left|right|array|required|valid"):
            entry()


def _strict_collection_input(kind: str) -> dict:
    raw = {
        "identity": {"version": 1},
        "metadata": {"deck_id": f"deck-{kind}", "title": "来源覆盖"},
        "presentation_contract": {
            "audience": "管理者",
            "objective": "核验来源覆盖",
            "decision_or_action": "确认覆盖",
            "duration_minutes": 10,
            "target_slides": 4,
        },
        "source_registry": [
            {
                "id": "source-document",
                "kind": "rendered-source",
                "file_name": "来源.html",
                "sha256": "a" * 64,
                "assurance": "rendered-source",
            }
        ],
        "sections": [
            {
                "id": f"section-{kind}",
                "title": "覆盖",
                "slides": [
                    {
                        "id": f"slide-{kind}",
                        "title": "覆盖结论",
                        "source_refs": ["trace-title", "trace-items"],
                        "intent": {
                            "evidence_refs": ["trace-title", "trace-items"],
                            "implication": "可追溯",
                        },
                        "components": [
                            {
                                "id": f"component-{kind}",
                                "kind": kind,
                                "data": {
                                    "items": [
                                        {
                                            "id": f"{kind}-item",
                                            "title": "来源事实",
                                            "text": "具备完整来源映射",
                                        }
                                    ]
                                },
                                "source_refs": ["trace-items"],
                            }
                        ],
                    }
                ],
            }
        ],
        "closing": {"title": "谢谢"},
        "legal": False,
        "source_trace": [
            {
                "id": "trace-title",
                "field_path": "sections[0].slides[0].title",
                "field_pointer": "/sections/0/slides/0/title",
                "source_excerpt": "覆盖结论",
                "verified": True,
                "source_id": "source-document",
                "locator": {"page": 1},
            },
            {
                "id": "trace-items",
                "field_path": "sections[0].slides[0].components[0].data.items",
                "field_pointer": "/sections/0/slides/0/components/0/data/items",
                "source_excerpt": "来源事实",
                "verified": True,
                "source_id": "source-document",
                "locator": {"page": 1},
            },
        ],
    }
    return raw


def test_strict_info_cards_coverage_is_complete_without_item_id_leaf():
    model = normalize_standard(_strict_collection_input("info-cards"), strict=True)
    deck = plan_standard(model)

    matrix = deck.metadata["source_trace_coverage_matrix"]
    component = next(entry for entry in matrix["entries"] if entry["kind"] == "component")
    assert matrix["result"] == "complete"
    assert component["result"] == "complete"
    assert all(not pointer.endswith("/id") for pointer in component["expected_field_pointers"])


def test_matrix_uncovered_fields_exclude_item_id_leaf():
    raw = _strict_collection_input("matrix")
    raw["source_trace"][1]["field_pointer"] = "/sections/0/slides/0/components/0/data/items/0/title"
    raw["source_trace"][1]["field_path"] = "sections[0].slides[0].components[0].data.items[0].title"
    model = normalize_standard(raw, strict=True)
    deck = plan_standard(model)

    component = next(
        entry
        for entry in deck.metadata["source_trace_coverage_matrix"]["entries"]
        if entry["kind"] == "component"
    )
    uncovered = [field["field_pointer"] for field in component["fields"] if field["result"] == "uncovered"]
    assert uncovered
    assert all(not pointer.endswith("/id") for pointer in uncovered)


@pytest.mark.parametrize(
    ("deck_id", "metadata_deck_id"),
    [
        ("", ""),
        ("sys.deck", "sys.deck"),
        ("UPPER", "UPPER"),
        ("deck-current", "deck-metadata"),
    ],
)
def test_structured_planner_revalidates_current_deck_identity_and_metadata_match(
    deck_id, metadata_deck_id
):
    model = normalize_standard(identity_input())
    metadata = dict(model.metadata)
    metadata["deck_id"] = metadata_deck_id

    with pytest.raises(ContractError, match="deck_id|identity|metadata"):
        plan_standard(replace(model, deck_id=deck_id, metadata=metadata))


def test_structured_planner_rejects_current_cross_layer_source_collision():
    model = normalize_standard(identity_input())
    object.__setattr__(model.source_trace[0], "id", model.deck_id)

    with pytest.raises(ContractError, match="duplicate|identity|source_trace"):
        plan_standard(model)


def test_structured_planner_rejects_current_deck_section_collision():
    model = normalize_standard(identity_input())
    section = replace(model.sections[0], id=model.deck_id)

    with pytest.raises(ContractError, match="duplicate|identity|deck_id|sections"):
        plan_standard(replace(model, sections=(section, *model.sections[1:])))


def test_structured_planner_rejects_current_cross_layer_item_collision():
    model = normalize_standard(one_collection_input("要点"))
    component = model.sections[0].slides[0].components[0]
    component.data["items"][0]["id"] = component.id

    with pytest.raises(ContractError, match="duplicate|identity|id"):
        plan_standard(model)


@pytest.mark.parametrize("shape", ["empty-sections", "empty-slides", "empty-components"])
def test_structured_planner_rejects_empty_current_model_shapes(shape):
    model = normalize_standard(identity_input())
    if shape == "empty-sections":
        malformed = replace(model, sections=(), fragment_projection=replace(model.fragment_projection, families=()))
    elif shape == "empty-slides":
        section = replace(model.sections[0], slides=())
        malformed = replace(model, sections=(section, *model.sections[1:]))
    else:
        slide = replace(model.sections[0].slides[0], components=())
        section = replace(model.sections[0], slides=(slide, *model.sections[0].slides[1:]))
        malformed = replace(model, sections=(section, *model.sections[1:]))

    with pytest.raises(ContractError, match="sections|slides|components|structured"):
        plan_standard(malformed)


@pytest.mark.parametrize(
    "payload",
    [None, 42, {"items": [], 1: "illegal", "future": "mixed"}],
)
def test_structured_planner_wraps_mutable_component_data_as_path_contract_error(payload):
    model = normalize_standard(identity_input())
    component = model.sections[0].slides[0].components[0]
    object.__setattr__(component, "data", payload)

    with pytest.raises(
        ContractError,
        match=r"sections\[0\]\.slides\[0\]\.components\[0\]\.data",
    ):
        plan_standard(model)


def test_legacy_planner_rejects_section_or_slide_v1_residue_not_component_ids():
    raw = identity_input()
    raw.pop("identity")
    legacy = normalize_standard(raw)

    plan_standard(legacy)
    assert legacy.deck_id == ""
    assert legacy.fragment_projection is None
    assert legacy.sections[0].slides[0].components[0].id == "component-metrics"

    residue_section = replace(legacy.sections[0], id="section-v1-residue")
    with pytest.raises(ContractError, match="legacy|residue|identity"):
        plan_standard(replace(legacy, sections=(residue_section, *legacy.sections[1:])))

    residue_slide = replace(legacy.sections[0].slides[0], id="slide-v1-residue")
    section_with_slide = replace(legacy.sections[0], slides=(residue_slide,))
    with pytest.raises(ContractError, match="legacy|residue|identity"):
        plan_standard(replace(legacy, sections=(section_with_slide, *legacy.sections[1:])))


def test_structured_planner_replays_comparison_closed_union_before_projection_drift():
    model = normalize_standard(comparison_input())
    component = model.sections[0].slides[0].components[0]
    component.data["items"] = [
        {
            "id": "comparison-item-current",
            "title": "并存输入",
            "text": "必须拒绝 mixed closed union",
        }
    ]
    forged = replace(
        model,
        fragment_projection=_standard_fragment_projection(model.sections),
    )

    with pytest.raises(ContractError, match="comparison.*exactly|comparison.*items"):
        plan_standard(forged)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("transform", "evil"),
        ("verified", "yes"),
        ("missing", 1),
        ("qualifiers", 42),
        ("qualifiers", ["not-a-tuple"]),
        ("legacy_transform", 42),
        ("legacy_transform", {}),
        ("legacy_transform", object()),
    ],
)
def test_structured_planner_replays_current_source_trace_contract(field, value):
    model = normalize_standard(identity_input())
    object.__setattr__(model.source_trace[0], field, value)

    with pytest.raises(ContractError, match=r"source_trace\[0\]"):
        plan_standard(model)
