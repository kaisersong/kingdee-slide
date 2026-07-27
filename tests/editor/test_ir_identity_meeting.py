from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from kingdee_slide.errors import ContractError
from kingdee_slide.canonical_json import canonical_json_bytes
from kingdee_slide.fragmentation import (
    FragmentPartitions,
    StructuralReplanFragmentPartitions,
    compare_fragment_partition_records,
    expected_source_fragment_partition_records,
    fragment_partition_signature,
    load_fragmentation_policy,
)
from kingdee_slide.ir import validate_structured_identity
from kingdee_slide.pipeline import generate_file
from kingdee_slide.registry import ScenarioRegistry
from kingdee_slide.scenarios.meeting_report import (
    MEETING_REPORT_SCENARIO,
    build_deck,
    normalize_meeting,
    plan_meeting,
)
from kingdee_slide.scenarios.meeting_report.normalize import _normalized_text_chars
from kingdee_slide.scenarios.meeting_report.model import MeetingListItem
from kingdee_slide.validation.issues import ValidationReport
from kingdee_slide.validation.ir import validate_deck_or_raise


ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "tests/fixtures/meeting-identity-v1.json"


def identity_input() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def registered_meeting():
    registry = ScenarioRegistry()
    return registry.register_from_manifest(
        MEETING_REPORT_SCENARIO,
        ROOT / "kingdee_slide/scenarios/meeting_report/manifest.json",
    )


def test_meeting_identity_fixture_uses_closed_stable_planner_path():
    raw = identity_input()
    model = normalize_meeting(raw)
    deck = plan_meeting(model)

    assert model.identity_version == 1
    assert model.deck_id == "meeting-board"
    assert model.fragment_projection is not None
    assert deck == build_deck(raw)
    assert deck.identity_version == 1
    assert deck.deck_id == "meeting-board"
    assert deck.fragment_partitions is not None
    assert [slide.id for slide in deck.slides] == [
        "sys.cover",
        "topic-growth",
        "detail-growth-actions",
        "sys.closing",
    ]
    assert all(slide.semantic_key == f"sem.{slide.id}" for slide in deck.slides)
    topic = next(slide for slide in deck.slides if slide.id == "topic-growth")
    recommendation = next(
        component for component in topic.components if component.kind == "bullet-list"
    )
    assert recommendation.id == "cmp.topic-growth.recommendations"
    assert [item["id"] for item in recommendation.data["items"]] == [
        "recommendation-focus",
        "recommendation-scale",
    ]
    detail = next(slide for slide in deck.slides if slide.id == "detail-growth-actions")
    assert detail.components[0].id == "cmp.detail-growth-actions.actions"
    assert detail.components[0].data["items"] == [
        {"id": "action-pilot", "text": "两周完成试点清单"}
    ]
    assert registered_meeting().validate_input(raw) is None
    assert MEETING_REPORT_SCENARIO.validate(model, deck).ok


@pytest.mark.parametrize(
    "mutate",
    [
        lambda raw: raw.__setitem__("identity", None),
        lambda raw: raw.__setitem__("identity", {}),
        lambda raw: raw.__setitem__("identity", {"version": 2}),
        lambda raw: raw["meeting"].pop("deck_id"),
        lambda raw: raw["meeting"].__setitem__("deck_id", "sys.meeting"),
        lambda raw: raw["topics"][0].pop("id"),
        lambda raw: raw["topics"][0].pop("recommendations"),
        lambda raw: raw["topics"][0].__setitem__("recommendations", ["legacy"]),
        lambda raw: raw["topics"][0].__setitem__(
            "recommendations", [{"id": "recommendation-focus", "text": "x", "extra": 1}]
        ),
        lambda raw: raw["closing"].__setitem__("next_steps", ["legacy"]),
        lambda raw: raw["requested_detail_pages"][0].__setitem__("topic_ref", 1),
    ],
)
def test_meeting_v1_raw_closed_contract_fails_before_legacy_coercion(mutate):
    raw = identity_input()
    mutate(raw)

    for entry in (
        lambda: normalize_meeting(raw),
        lambda: build_deck(raw),
        lambda: registered_meeting().validate_input(raw),
    ):
        with pytest.raises(
            ContractError,
            match="identity|deck_id|topics|recommendations|next_steps|topic_ref",
        ):
            entry()


@pytest.mark.parametrize(
    "mutate",
    [
        lambda raw: raw["source_trace"][0].__setitem__("id", "topic-growth"),
        lambda raw: raw["requested_detail_pages"][0].__setitem__("id", "topic-growth"),
        lambda raw: raw["requested_detail_pages"][0].__setitem__(
            "source_ref", "missing-source"
        ),
        lambda raw: raw["source_trace"][0].__setitem__("verified", False),
        lambda raw: raw["source_trace"][0].__setitem__("missing", True),
        lambda raw: raw["requested_detail_pages"].append(
            {
                "id": "detail-growth-actions-copy",
                "type": "actions",
                "topic_ref": "topic-growth",
                "source_ref": "source-detail-intent",
            }
        ),
    ],
)
def test_meeting_v1_detail_and_global_seed_contract_is_fail_closed(mutate):
    raw = identity_input()
    mutate(raw)

    with pytest.raises(
        ContractError, match="duplicate|source_ref|source_trace|verified|missing|detail"
    ):
        normalize_meeting(raw)


def test_meeting_v1_rebuilds_current_projection_and_rejects_mutable_tamper():
    model = normalize_meeting(identity_input())
    topic = model.topics[0]
    recommendation = topic.recommendation_items[0]
    object.__setattr__(recommendation, "text", "x" * 601)

    with pytest.raises(ContractError, match="projection|fragment|recommendations"):
        plan_meeting(model)


def test_meeting_identity_absent_keeps_legacy_ids_and_flexible_lists():
    raw = identity_input()
    raw.pop("identity")
    raw["meeting"].pop("deck_id")
    raw["meeting"].update(
        {
            "edition": "2026-Q3",
            "date_location": "7 月 27 日 · 深圳",
            "speaker": "汇报人",
            "department": "经营部",
            "classification": "04-internal",
            "confidentiality": "内部",
        }
    )
    raw["topics"][0].pop("id")
    raw["topics"][0]["recommendations"] = ["legacy suggestion"]
    raw["requested_detail_pages"][0] = {
        "type": "actions",
        "topic": 1,
        "source_ref": "source-detail-intent",
    }
    raw["source_trace"].extend(
        {
            "id": f"source-legacy-cover-{index}",
            "field_path": field_path,
            "source_excerpt": "legacy cover source",
            "transform": "copy",
            "verified": True,
            "missing": False,
        }
        for index, field_path in enumerate(
            (
                "meeting.title",
                "meeting.subtitle",
                "meeting.group",
                "meeting.edition",
                "meeting.date_location",
                "meeting.speaker",
                "meeting.department",
                "meeting.classification",
                "meeting.confidentiality",
                "report.purpose",
            ),
            start=1,
        )
    )

    deck = build_deck(raw)
    cover = deck.slides[0]

    assert deck.identity_version is None
    assert deck.fragment_partitions is None
    assert any(slide.id == "slide-topic-01" for slide in deck.slides)
    assert set(cover.source_refs) == {
        f"source-legacy-cover-{index}" for index in range(1, 8)
    }


@pytest.mark.parametrize(
    ("value", "expected"),
    [("中文", 2), ("😀", 1), ("e\u0301", 1), ("a\r\nb\rc\n", 6), (" a\t ", 4)],
)
def test_meeting_recommendation_text_chars_match_frozen_standard_semantics(
    value, expected
):
    assert _normalized_text_chars(value, "test") == expected


def _density_input(*texts: str) -> dict:
    raw = identity_input()
    raw["topics"][0]["recommendations"] = [
        {"id": f"recommendation-{index:02d}", "text": text}
        for index, text in enumerate(texts, start=1)
    ]
    return raw


def _with_recommendation_sources(raw: dict) -> dict:
    raw["source_trace"].extend(
        {
            "id": f"src-rec-{topic['id'].removeprefix('topic-')}",
            "field_path": f"topics[{index}].recommendations",
            "source_excerpt": f"{topic['title']}建议来源",
            "transform": "copy",
            "verified": True,
            "missing": False,
        }
        for index, topic in enumerate(raw["topics"])
    )
    return raw


def _repoint_recommendation_sources(raw: dict) -> dict:
    paths = {
        f"src-rec-{topic['id'].removeprefix('topic-')}": f"topics[{index}].recommendations"
        for index, topic in enumerate(raw["topics"])
    }
    for trace in raw["source_trace"]:
        if trace["id"] in paths:
            trace["field_path"] = paths[trace["id"]]
    return raw


def _records(raw: dict):
    model = normalize_meeting(raw)
    return expected_source_fragment_partition_records(
        model.fragment_projection,
        load_fragmentation_policy(),
    )


def _assert_fragment_emission(model, deck) -> None:
    records = expected_source_fragment_partition_records(
        model.fragment_projection,
        load_fragmentation_policy(),
    )
    assert deck.fragment_partitions is not None
    assert deck.fragment_partitions.families == records
    assert _trace_bytes(deck) == _trace_bytes(model)
    slides = {slide.id: slide for slide in deck.slides}
    members: list[str] = []
    topics = {topic.id: (index, topic) for index, topic in enumerate(model.topics)}
    for record in records:
        topic_index, topic = topics[record.base_slide_id]
        expected_refs = tuple(
            trace.id
            for trace in model.source_trace
            if trace.field_path == f"topics[{topic_index}].recommendations"
            or trace.field_path.startswith(f"topics[{topic_index}].recommendations[")
        )
        assert expected_refs
        assert record.input_member_ids == tuple(
            item.id for item in topic.recommendation_items
        )
        for fragment in record.fragments:
            slide = slides[fragment.slide_id]
            assert slide.semantic_key == fragment.semantic_key
            component = next(
                item for item in slide.components if item.id == fragment.component_id
            )
            assert component.source_refs == expected_refs
            assert (
                tuple(item["id"] for item in component.data["items"])
                == fragment.member_ids
            )
            members.extend(fragment.member_ids)
    expected_members = [
        member for record in records for member in record.input_member_ids
    ]
    assert sorted(members) == sorted(expected_members)
    assert len(members) == len(set(members))


def _trace_bytes(value) -> bytes:
    return canonical_json_bytes(
        {"source_trace": [trace.to_dict() for trace in value.source_trace]}
    )


def test_meeting_density_records_drive_emission_and_single_membership():
    raw = _with_recommendation_sources(_density_input(*("x" * 101 for _ in range(7))))
    model = normalize_meeting(raw)
    deck = plan_meeting(model)
    record = deck.fragment_partitions.families[0]

    assert len(record.fragments) == 2
    assert [fragment.slide_id for fragment in record.fragments] == [
        "topic-growth",
        "topic-growth.part-02",
    ]
    emitted = [
        item["id"]
        for slide in deck.slides
        if slide.id in {fragment.slide_id for fragment in record.fragments}
        for component in slide.components
        if component.id in {fragment.component_id for fragment in record.fragments}
        for item in component.data["items"]
    ]
    assert emitted == list(record.input_member_ids)
    assert deck.fragment_partitions.families == _records(raw)
    _assert_fragment_emission(model, deck)


def test_meeting_density_replan_changes_only_frozen_facts_not_user_seeds():
    below_raw = _with_recommendation_sources(_density_input("x" * 300, "y" * 300))
    crossing_raw = _with_recommendation_sources(_density_input("x" * 301, "y" * 300))
    below_model = normalize_meeting(below_raw)
    crossing_model = normalize_meeting(crossing_raw)
    below = _records(below_raw)
    crossing = _records(crossing_raw)

    assert below[0].input_member_ids == crossing[0].input_member_ids
    assert (
        below_model.fragment_projection.families[0].members[0].weight_facts
        != crossing_model.fragment_projection.families[0].members[0].weight_facts
    )
    comparison = compare_fragment_partition_records(below, crossing)
    assert isinstance(comparison, StructuralReplanFragmentPartitions)
    change = comparison.changes[0]
    assert change.reason == "family-record-changed"
    assert change.actual_fragments == below[0].fragments
    assert change.expected_fragments == crossing[0].fragments
    assert change.actual_signature_digest == below[0].signature_digest
    assert change.expected_signature_digest == crossing[0].signature_digest
    assert below[0].partitions != crossing[0].partitions
    assert below[0].signature_digest != crossing[0].signature_digest
    below_deck = plan_meeting(below_model)
    crossing_deck = plan_meeting(crossing_model)
    assert _trace_bytes(below_deck) == _trace_bytes(crossing_deck)
    _assert_fragment_emission(below_model, below_deck)
    _assert_fragment_emission(crossing_model, crossing_deck)


def test_meeting_same_length_copy_and_topic_reorder_keep_user_seed_projection():
    first = _with_recommendation_sources(identity_input())
    changed = _with_recommendation_sources(identity_input())
    changed["topics"][0]["recommendations"][0]["text"] = "聚焦高价值用户"

    first_projection = normalize_meeting(first).fragment_projection
    changed_projection = normalize_meeting(changed).fragment_projection

    assert first_projection.families[0].members[0].member_id == "recommendation-focus"
    assert changed_projection.families[0].members[0].member_id == "recommendation-focus"
    assert (
        first_projection.families[0].members[0].weight_facts
        == changed_projection.families[0].members[0].weight_facts
    )
    assert _records(first) == _records(changed)
    _assert_fragment_emission(
        normalize_meeting(first), plan_meeting(normalize_meeting(first))
    )
    _assert_fragment_emission(
        normalize_meeting(changed), plan_meeting(normalize_meeting(changed))
    )


@pytest.mark.parametrize(
    "excerpt",
    [
        "行动页事实记录",
        "请单独生成指标页",
        "如果需要请单独生成行动页",
        "不要单独生成行动页",
        "有人说请单独生成行动页",
    ],
)
def test_meeting_detail_negative_intent_matrix_is_fail_closed(excerpt):
    raw = identity_input()
    raw["source_trace"][0]["source_excerpt"] = excerpt

    with pytest.raises(ContractError, match="source_ref|intent"):
        normalize_meeting(raw)


def test_meeting_optional_visible_list_present_as_null_is_not_legacy_absence():
    raw = identity_input()
    raw["topics"][0]["actions"] = None

    with pytest.raises(ContractError, match="actions.*array"):
        normalize_meeting(raw)


@pytest.mark.parametrize(
    "mutate",
    [
        lambda model: object.__setattr__(model.topics[0], "id", "topic-tampered"),
        lambda model: object.__setattr__(
            model.topics[0].recommendation_items[0], "id", "item-tampered"
        ),
        lambda model: object.__setattr__(
            model.requested_detail_pages[0], "id", "sys.detail"
        ),
        lambda model: object.__setattr__(model.source_trace[0], "id", "sys.source"),
    ],
)
def test_meeting_current_identity_tamper_rejects_projection_or_ledger(mutate):
    model = normalize_meeting(identity_input())
    mutate(model)

    with pytest.raises(
        ContractError,
        match="identity|projection|fragment|topics|source_trace|requested",
    ):
        plan_meeting(model)


def test_legacy_planner_rejects_structured_topic_item_and_request_residue():
    raw = identity_input()
    raw.pop("identity")
    raw["meeting"].pop("deck_id")
    raw["topics"][0].pop("id")
    raw["topics"][0]["recommendations"] = ["legacy"]
    raw["requested_detail_pages"] = []
    legacy = normalize_meeting(raw)
    object.__setattr__(legacy.topics[0], "id", "topic-residue")

    with pytest.raises(ContractError, match="legacy|residue"):
        plan_meeting(legacy)


def _two_topic_input() -> dict:
    raw = identity_input()
    raw["topics"].append(
        {
            "id": "topic-efficiency",
            "title": "效率",
            "question": "如何提升效率？",
            "recommendations": [
                {"id": "recommendation-automation", "text": "自动化重复工作"},
                {"id": "recommendation-template", "text": "沉淀交付模板"},
            ],
        }
    )
    return _with_recommendation_sources(raw)


def _record_map(raw: dict):
    records = _records(raw)
    return {record.base_slide_id: record for record in records}


def test_meeting_topic_reorder_and_insert_preserve_existing_family_records_and_mapping():
    original = _two_topic_input()
    reordered = _two_topic_input()
    reordered["topics"].reverse()
    _repoint_recommendation_sources(reordered)
    inserted = _two_topic_input()
    inserted["topics"].insert(
        0,
        {
            "id": "topic-new",
            "title": "新议题",
            "question": "如何准备新议题？",
            "recommendations": [{"id": "recommendation-new", "text": "先确认范围"}],
        },
    )
    inserted["source_trace"].append(
        {
            "id": "src-rec-new",
            "field_path": "topics[0].recommendations",
            "source_excerpt": "新议题建议来源",
            "transform": "copy",
            "verified": True,
            "missing": False,
        }
    )
    _repoint_recommendation_sources(inserted)

    baseline = _record_map(original)
    assert _record_map(reordered) == baseline
    after_insert = _record_map(inserted)
    for topic_id in baseline:
        assert after_insert[topic_id] == baseline[topic_id]

    for variant in (original, reordered, inserted):
        model = normalize_meeting(variant)
        _assert_fragment_emission(model, plan_meeting(model))


def test_meeting_sibling_reorder_and_insert_only_change_affected_family_record():
    original = _two_topic_input()
    reordered = _two_topic_input()
    reordered["topics"][0]["recommendations"].reverse()
    inserted = _two_topic_input()
    inserted["topics"][0]["recommendations"].append(
        {"id": "recommendation-added", "text": "补充新建议"}
    )

    baseline = _records(original)
    sibling_decks = []
    for raw in (reordered, inserted):
        changed = _records(raw)
        comparison = compare_fragment_partition_records(baseline, changed)
        assert isinstance(comparison, StructuralReplanFragmentPartitions)
        assert {change.key.base_slide_id for change in comparison.changes} == {
            "topic-growth"
        }
        change = comparison.changes[0]
        baseline_record = next(
            record for record in baseline if record.base_slide_id == "topic-growth"
        )
        changed_record = next(
            record for record in changed if record.base_slide_id == "topic-growth"
        )
        assert change.actual_fragments == baseline_record.fragments
        assert change.expected_fragments == changed_record.fragments
        assert change.actual_signature_digest == baseline_record.signature_digest
        assert change.expected_signature_digest == changed_record.signature_digest
        unchanged = next(
            record for record in changed if record.base_slide_id == "topic-efficiency"
        )
        assert unchanged == next(
            record for record in baseline if record.base_slide_id == "topic-efficiency"
        )
    for variant in (original, reordered, inserted):
        model = normalize_meeting(variant)
        deck = plan_meeting(model)
        _assert_fragment_emission(model, deck)
        sibling_decks.append(deck)
    assert _trace_bytes(sibling_decks[0]) == _trace_bytes(sibling_decks[1])
    assert _trace_bytes(sibling_decks[0]) == _trace_bytes(sibling_decks[2])


@pytest.mark.parametrize(
    "mutate",
    [
        lambda raw: raw.__setitem__("unknown", 1),
        lambda raw: raw["meeting"].__setitem__("unknown", 1),
        lambda raw: raw["report"].__setitem__("unknown", 1),
        lambda raw: raw["closing"].__setitem__("unknown", 1),
        lambda raw: raw["topics"][0].__setitem__("unknown", 1),
        lambda raw: raw["source_trace"][0].__setitem__("unknown", 1),
        lambda raw: raw["source_trace"][0].__setitem__("transform", 42),
        lambda raw: raw["source_trace"][0].__setitem__("qualifiers", 42),
    ],
)
def test_meeting_v1_raw_closed_objects_reject_unknown_and_bad_source_types(mutate):
    raw = identity_input()
    mutate(raw)

    with pytest.raises(ContractError):
        normalize_meeting(raw)


@pytest.mark.parametrize(
    "mutate",
    [
        lambda raw: raw["meeting"].__setitem__("title", 42),
        lambda raw: raw["meeting"].__setitem__("brand_profile", []),
        lambda raw: raw["meeting"].__setitem__("brand_profile", "unknown"),
        lambda raw: raw["meeting"].__setitem__("classification", {}),
        lambda raw: raw["meeting"].__setitem__("classification", "unknown"),
        lambda raw: raw["meeting"].__setitem__("confidentiality", 42),
        lambda raw: raw["report"].__setitem__("purpose", 42),
        lambda raw: raw["topics"][0].__setitem__("question", 42),
        lambda raw: raw["closing"].__setitem__("summary", 42),
        lambda raw: raw["source_trace"][0].pop("field_path"),
        lambda raw: raw["source_trace"][0].__setitem__("field_path", ""),
        lambda raw: raw["source_trace"][0].__setitem__("field_path", " \t "),
        lambda raw: raw["source_trace"][0].pop("source_excerpt"),
        lambda raw: raw["source_trace"][0].__setitem__("transform", "unknown"),
        lambda raw: raw["source_trace"][0].__setitem__("legacy_transform", 42),
        lambda raw: raw["source_trace"][0].__setitem__("verified", 1),
        lambda raw: raw["source_trace"][0].__setitem__("missing", 0),
        lambda raw: raw["source_trace"][0].__setitem__("qualifiers", ("x",)),
        lambda raw: raw["source_trace"][0].__setitem__("qualifiers", [42]),
        lambda raw: raw["requested_detail_pages"][0].__setitem__("type", []),
    ],
)
def test_meeting_v1_raw_display_and_source_schema_parity(mutate):
    raw = identity_input()
    mutate(raw)

    for entry in (
        lambda: normalize_meeting(raw),
        lambda: build_deck(raw),
        lambda: registered_meeting().validate_input(raw),
    ):
        with pytest.raises(ContractError):
            entry()


def test_meeting_v1_condense_trace_remains_a_legal_legacy_alias():
    raw = identity_input()
    raw["source_trace"][0]["transform"] = "condense"

    model = normalize_meeting(raw)

    assert model.source_trace[0].transform == "summarize"
    assert model.source_trace[0].legacy_transform == "condense"
    assert registered_meeting().validate_input(raw) is None


def test_meeting_v1_strict_trace_covers_visible_leaves_not_identity_or_empty_lists():
    raw = identity_input()
    raw["meeting"]["classification"] = "04-internal"
    raw["meeting"]["confidentiality"] = "内部"
    raw["topics"][0]["risks"] = [{"id": "risk-unrequested", "text": "未授权风险"}]
    raw["source_trace"] = [
        {
            "id": "source-detail-intent",
            "field_path": "user_request",
            "source_excerpt": "请为增长议题单独生成行动页",
            "transform": "copy",
            "verified": True,
            "missing": False,
        }
    ] + [
        {
            "id": f"source-{index}",
            "field_path": field_path,
            "source_excerpt": "已确认来源",
            "transform": "copy",
            "verified": True,
            "missing": False,
        }
        for index, field_path in enumerate(
            (
                "meeting.title",
                "meeting.subtitle",
                "meeting.group",
                "meeting.classification",
                "meeting.confidentiality",
                "report.purpose",
                "topics[0].title",
                "topics[0].question",
                "topics[0].stance",
                "topics[0].recommendations",
                "topics[0].actions",
                "closing.summary",
            ),
            start=2,
        )
    ]

    model = normalize_meeting(raw, strict_trace=True)
    deck = plan_meeting(model)
    cover = deck.slides[0]
    purpose_trace = next(
        trace.id for trace in model.source_trace if trace.field_path == "report.purpose"
    )
    classification_trace = next(
        trace.id
        for trace in model.source_trace
        if trace.field_path == "meeting.classification"
    )
    confidentiality_trace = next(
        trace.id
        for trace in model.source_trace
        if trace.field_path == "meeting.confidentiality"
    )

    assert model.normalization_report.ok
    assert purpose_trace in cover.source_refs
    assert classification_trace in cover.source_refs
    assert confidentiality_trace in cover.source_refs

    raw["source_trace"] = [
        trace
        for trace in raw["source_trace"]
        if trace["field_path"] != "report.purpose"
    ]
    missing = normalize_meeting(raw, strict_trace=True)
    assert "meeting_source_trace_uncovered" in {
        issue.code for issue in missing.normalization_report.fatal
    }


@pytest.mark.parametrize("topic_index", [True, 1.0, "1", None])
def test_meeting_current_detail_topic_index_requires_exact_int(topic_index):
    model = normalize_meeting(identity_input())
    object.__setattr__(model.requested_detail_pages[0], "topic_index", topic_index)

    with pytest.raises(ContractError, match="topic_index"):
        plan_meeting(model)


def test_meeting_policy_rejects_structured_capability_downgrade_and_forged_envelope():
    model = normalize_meeting(identity_input())
    deck = plan_meeting(model)
    object.__setattr__(deck, "identity_version", None)
    object.__setattr__(deck, "fragment_partitions", None)

    report = MEETING_REPORT_SCENARIO.validate(model, deck)

    assert "meeting_structured_capability" in {issue.code for issue in report.issues}


@pytest.mark.parametrize(
    "mutate",
    [
        lambda projection: object.__setattr__(projection, "version", True),
        lambda projection: object.__setattr__(projection, "version", 1.0),
        lambda projection: object.__setattr__(
            projection.families[0].members[0],
            "weight_facts",
            tuple(
                (key, float(value) if key == "text_chars" else value)
                for key, value in projection.families[0]
                .members[0]
                .weight_facts
            ),
        ),
    ],
)
def test_meeting_planner_replays_stored_projection_exact_types(mutate):
    model = normalize_meeting(identity_input())
    mutate(model.fragment_projection)

    with pytest.raises(ContractError, match="projection|weight fact"):
        plan_meeting(model)


@pytest.mark.parametrize("identity_version", [None, False, 0, 2, "1"])
@pytest.mark.parametrize("boundary", ["scenario", "validated-deck"])
def test_meeting_policy_rejects_structured_envelope_capability_residue_without_model(
    identity_version,
    boundary,
):
    deck = plan_meeting(normalize_meeting(identity_input()))
    object.__setattr__(deck, "identity_version", identity_version)

    if boundary == "scenario":
        report = MEETING_REPORT_SCENARIO.validate(None, deck)
        assert not report.ok
        assert "meeting_structured_identity" in {
            issue.code for issue in report.issues
        }
    else:
        with pytest.raises(ContractError, match="deck validation failed"):
            validate_deck_or_raise(
                deck,
                scenario=MEETING_REPORT_SCENARIO,
                model=None,
            )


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
        lambda deck: object.__setattr__(
            deck.fragment_partitions.families[0], "round_number", 1.0
        ),
    ],
)
def test_meeting_policy_replays_exact_numeric_identity_and_envelope(mutate):
    model = normalize_meeting(identity_input())
    deck = plan_meeting(model)
    mutate(deck)

    report = MEETING_REPORT_SCENARIO.validate(model, deck)

    assert not report.ok
    with pytest.raises(ContractError, match="deck validation failed"):
        validate_deck_or_raise(deck, scenario=MEETING_REPORT_SCENARIO, model=model)


@pytest.mark.parametrize(("field", "value"), [("verified", 1), ("missing", 0)])
def test_meeting_policy_replays_exact_source_trace_booleans(field, value):
    model = normalize_meeting(identity_input())
    deck = plan_meeting(model)
    forged_trace = replace(deck.source_trace[0], **{field: value})
    forged = replace(
        deck,
        source_trace=(forged_trace, *deck.source_trace[1:]),
    )

    report = MEETING_REPORT_SCENARIO.validate(model, forged)

    assert not report.ok
    with pytest.raises(ContractError, match="deck validation failed"):
        validate_deck_or_raise(forged, scenario=MEETING_REPORT_SCENARIO, model=model)


@pytest.mark.parametrize(
    "mutate",
    [
        lambda envelope: object.__setattr__(envelope, "families", None),
        lambda envelope: object.__setattr__(envelope, "families", (42,)),
        lambda envelope: object.__setattr__(envelope, "policy_ref", None),
        lambda envelope: object.__setattr__(envelope.families[0], "fragments", None),
    ],
)
def test_meeting_policy_contains_malformed_envelope_errors(mutate):
    model = normalize_meeting(identity_input())
    deck = plan_meeting(model)
    mutate(deck.fragment_partitions)

    report = MEETING_REPORT_SCENARIO.validate(model, deck)

    assert not report.ok
    with pytest.raises(ContractError, match="deck validation failed"):
        validate_deck_or_raise(deck, scenario=MEETING_REPORT_SCENARIO, model=model)


def test_meeting_policy_rejects_forged_partition_and_wrong_owner_provenance():
    model = normalize_meeting(identity_input())
    forged = plan_meeting(model)
    record = forged.fragment_partitions.families[0]
    forged_member_ids = ("recommendation-forged", "recommendation-scale")
    forged_partitions = (forged_member_ids,)
    forged_signature = fragment_partition_signature(
        policy_digest=forged.fragment_partitions.policy_ref.digest,
        stage=record.stage,
        family_kind=record.family_kind,
        base_slide_id=record.base_slide_id,
        base_component_id=record.base_component_id,
        operations=record.operations,
        round_number=record.round_number,
        parent_signature_digest=record.parent_signature_digest,
        partitions=forged_partitions,
    )
    forged_record = replace(
        record,
        input_member_ids=forged_member_ids,
        partitions=forged_partitions,
        fragments=(replace(record.fragments[0], member_ids=forged_member_ids),),
        signature_digest=forged_signature,
    )
    object.__setattr__(
        forged,
        "fragment_partitions",
        replace(forged.fragment_partitions, families=(forged_record,)),
    )
    topic = next(slide for slide in forged.slides if slide.id == "topic-growth")
    component = next(item for item in topic.components if item.kind == "bullet-list")
    component.data["items"][0]["id"] = "recommendation-forged"

    validate_structured_identity(forged)

    report = MEETING_REPORT_SCENARIO.validate(model, forged)

    assert "meeting_structured_model_deck" in {issue.code for issue in report.issues}

    wrong_owner = plan_meeting(model)
    topic = next(slide for slide in wrong_owner.slides if slide.id == "topic-growth")
    component = next(item for item in topic.components if item.kind == "bullet-list")
    object.__setattr__(component, "source_refs", ("source-detail-intent",))

    validate_structured_identity(wrong_owner)

    report = MEETING_REPORT_SCENARIO.validate(model, wrong_owner)

    assert "meeting_structured_model_deck" in {issue.code for issue in report.issues}


def test_legacy_planner_rejects_metadata_deck_id_residue():
    raw = identity_input()
    raw.pop("identity")
    raw["meeting"].pop("deck_id")
    raw["topics"][0].pop("id")
    raw["topics"][0]["recommendations"] = ["legacy"]
    raw["requested_detail_pages"] = []
    legacy = normalize_meeting(raw)
    legacy.metadata["deck_id"] = "meeting-residue"

    with pytest.raises(ContractError, match="legacy|residue"):
        plan_meeting(legacy)


def test_meeting_structured_planner_never_calls_legacy_density_splitter(monkeypatch):
    import kingdee_slide.scenarios.meeting_report.plan as plan_module

    def forbidden(*args, **kwargs):
        raise AssertionError("legacy splitter must not run")

    monkeypatch.setattr(plan_module, "split_items_by_density", forbidden)

    deck = plan_meeting(normalize_meeting(identity_input()))

    assert deck.identity_version == 1


def test_meeting_current_model_rejects_non_item_before_projection_access():
    model = normalize_meeting(identity_input())
    object.__setattr__(model.topics[0], "recommendation_items", (42,))

    with pytest.raises(ContractError, match=r"topics\[0\]\.recommendations\[0\]"):
        plan_meeting(model)


def test_meeting_current_model_rejects_trace_and_stored_projection_tamper():
    trace_model = normalize_meeting(identity_input())
    object.__setattr__(trace_model.source_trace[0], "transform", "evil")
    with pytest.raises(ContractError, match=r"source_trace\[0\]"):
        plan_meeting(trace_model)

    projection_model = normalize_meeting(identity_input())
    member = projection_model.fragment_projection.families[0].members[0]
    object.__setattr__(
        member, "weight_facts", (("member_count", 1), ("text_chars", 99))
    )
    with pytest.raises(ContractError, match="projection|fragment"):
        plan_meeting(projection_model)


def test_meeting_public_generate_file_uses_structured_path_and_invalid_input_skips_plan(
    tmp_path, monkeypatch
):
    import kingdee_slide.scenarios.meeting_report as meeting_module

    source = tmp_path / "meeting.json"
    output = tmp_path / "meeting.html"
    source.write_text(json.dumps(identity_input()), encoding="utf-8")
    result = generate_file(
        "meeting-report",
        source,
        output,
        browser_runner=lambda _: ValidationReport(),
    )
    assert result.report.ok
    assert output.exists()

    invalid = identity_input()
    invalid["identity"] = None
    source.write_text(json.dumps(invalid), encoding="utf-8")
    monkeypatch.setattr(
        meeting_module, "plan_meeting", lambda model: pytest.fail("plan called")
    )
    failed = generate_file(
        "meeting-report",
        source,
        output,
        browser_runner=lambda _: ValidationReport(),
    )
    assert not failed.report.ok


@pytest.mark.parametrize(
    "mutate",
    [
        lambda raw: raw.__setitem__("identity", None),
        lambda raw: raw.__setitem__("identity", []),
        lambda raw: raw.__setitem__("identity", {}),
        lambda raw: raw.__setitem__("identity", {"version": 1, "extra": True}),
        lambda raw: raw.__setitem__("identity", {"version": 2}),
        lambda raw: raw["meeting"].pop("deck_id"),
        lambda raw: raw["meeting"].__setitem__("deck_id", "sys.meeting"),
        lambda raw: raw["meeting"].__setitem__("brand_profile", []),
        lambda raw: raw["meeting"].__setitem__("classification", {}),
        lambda raw: raw["topics"][0].pop("id"),
        lambda raw: raw["topics"][0].__setitem__("id", "topic-growth.part-02"),
        lambda raw: raw["topics"][0].pop("recommendations"),
        lambda raw: raw["topics"][0].__setitem__("recommendations", []),
        lambda raw: raw["topics"][0].__setitem__("recommendations", ["legacy"]),
        lambda raw: raw["topics"][0]["recommendations"][0].__setitem__(
            "id", "sys.recommendation"
        ),
        lambda raw: raw["topics"][0]["recommendations"][1].__setitem__(
            "id", "recommendation-focus"
        ),
        lambda raw: raw["closing"].__setitem__("next_steps", ["legacy"]),
        lambda raw: raw["source_trace"][0].__setitem__("id", "topic-growth"),
        lambda raw: raw["source_trace"][0].__setitem__("id", "sys.source"),
        lambda raw: raw["source_trace"][0].__setitem__("field_path", " \t "),
        lambda raw: raw["source_trace"][0].__setitem__("verified", False),
        lambda raw: raw["source_trace"][0].__setitem__("missing", True),
        lambda raw: raw["source_trace"][0].__setitem__(
            "source_excerpt", "请为增长议题单独生成风险页"
        ),
        lambda raw: raw["source_trace"][0].__setitem__(
            "source_excerpt", "如果需要请为增长议题生成行动页"
        ),
        lambda raw: raw["source_trace"][0].__setitem__(
            "source_excerpt", "不要为增长议题生成行动页"
        ),
        lambda raw: raw["requested_detail_pages"][0].__setitem__("type", []),
        lambda raw: raw["requested_detail_pages"][0].__setitem__(
            "id", "detail-growth-actions.part-02"
        ),
        lambda raw: raw["requested_detail_pages"][0].__setitem__(
            "source_ref", "missing"
        ),
        lambda raw: raw["requested_detail_pages"][0].__setitem__(
            "topic_ref", "missing"
        ),
        lambda raw: raw["requested_detail_pages"][0].__setitem__("topic_ref", 1),
        lambda raw: raw["requested_detail_pages"].append(
            {
                **raw["requested_detail_pages"][0],
                "type": "metrics",
            }
        ),
        lambda raw: raw["requested_detail_pages"].append(
            {
                **raw["requested_detail_pages"][0],
                "id": "detail-growth-actions-copy",
            }
        ),
    ],
)
def test_meeting_public_invalid_identity_matrix_never_calls_planner(
    tmp_path, monkeypatch, mutate
):
    import kingdee_slide.scenarios.meeting_report as meeting_module

    raw = identity_input()
    mutate(raw)

    for entry in (
        lambda: normalize_meeting(raw),
        lambda: build_deck(raw),
        lambda: registered_meeting().normalize(raw),
    ):
        with pytest.raises(ContractError):
            entry()

    source = tmp_path / "invalid-meeting.json"
    output = tmp_path / "invalid-meeting.html"
    source.write_text(json.dumps(raw), encoding="utf-8")
    monkeypatch.setattr(
        meeting_module, "plan_meeting", lambda _: pytest.fail("plan called")
    )

    result = generate_file(
        "meeting-report",
        source,
        output,
        browser_runner=lambda _: ValidationReport(),
    )

    assert not result.report.ok
    assert not output.exists()


def test_meeting_strict_trace_uses_normalized_closing_fallback_and_owner():
    raw = identity_input()
    raw["closing"]["summary"] = " \t "
    raw["source_trace"] = [
        {
            "id": "source-detail-intent",
            "field_path": "user_request",
            "source_excerpt": "请为增长议题单独生成行动页",
            "transform": "copy",
            "verified": True,
            "missing": False,
        }
    ] + [
        {
            "id": f"source-visible-{index}",
            "field_path": field_path,
            "source_excerpt": "已确认来源",
            "transform": "copy",
            "verified": True,
            "missing": False,
        }
        for index, field_path in enumerate(
            (
                "meeting.title",
                "meeting.subtitle",
                "meeting.group",
                "report.purpose",
                "topics[0].title",
                "topics[0].question",
                "topics[0].stance",
                "topics[0].recommendations",
                "topics[0].actions",
                "closing.summary",
            ),
            start=1,
        )
    ]

    missing = normalize_meeting(raw, strict_trace=True)

    assert "meeting_source_trace_uncovered" in {
        issue.code for issue in missing.normalization_report.fatal
    }

    raw["source_trace"].append(
        {
            "id": "source-report-summary",
            "field_path": "report.summary",
            "source_excerpt": "已确认会议总结",
            "transform": "copy",
            "verified": True,
            "missing": False,
        }
    )
    model = normalize_meeting(raw, strict_trace=True)
    deck = plan_meeting(model)
    closing = deck.slides[-1]

    assert model.normalization_report.ok
    assert closing.subtitle == raw["report"]["summary"]
    assert "source-report-summary" in closing.source_refs
    assert "source-visible-10" not in closing.source_refs

    raw["report"]["summary"] = " \n "
    generated_model = normalize_meeting(raw, strict_trace=True)
    generated_closing = plan_meeting(generated_model).slides[-1]

    assert generated_model.normalization_report.ok
    assert generated_closing.subtitle == "待补充：会议总结"
    assert generated_closing.source_refs == ()


@pytest.mark.parametrize(
    ("container", "field", "field_path", "owner_role"),
    [
        ("meeting", "title", "meeting.title", "cover"),
        ("meeting", "subtitle", "meeting.subtitle", "cover"),
        ("report", "purpose", "report.purpose", "cover"),
        ("topic", "question", "topics[0].question", "content"),
        ("topic", "title", "topics[0].title", "content"),
        (
            "meeting",
            "confidentiality",
            "meeting.confidentiality",
            "cover",
        ),
    ],
)
def test_meeting_structured_owner_ignores_normalized_away_trace(
    container, field, field_path, owner_role
):
    raw = identity_input()
    raw["meeting"].update(
        {
            "classification": "04-internal",
            "confidentiality": "内部",
        }
    )
    target = raw["topics"][0] if container == "topic" else raw[container]
    target[field] = " \t "
    visible_paths = (
        "meeting.title",
        "meeting.subtitle",
        "meeting.group",
        "meeting.classification",
        "meeting.confidentiality",
        "report.purpose",
        "report.summary",
        "topics[0].title",
        "topics[0].question",
        "topics[0].stance",
        "topics[0].recommendations",
        "topics[0].actions",
        "closing.summary",
    )
    trace_ids = {
        path: f"source-owner-{index}"
        for index, path in enumerate(visible_paths, start=1)
    }
    raw["source_trace"] = [
        {
            "id": "source-detail-intent",
            "field_path": "user_request",
            "source_excerpt": "请为增长议题单独生成行动页",
            "transform": "copy",
            "verified": True,
            "missing": False,
        }
    ] + [
        {
            "id": trace_ids[path],
            "field_path": path,
            "source_excerpt": "已确认来源",
            "transform": "copy",
            "verified": True,
            "missing": False,
        }
        for path in visible_paths
    ]

    model = normalize_meeting(raw, strict_trace=True)
    deck = plan_meeting(model)
    owner = next(slide for slide in deck.slides if slide.role == owner_role)

    assert model.normalization_report.ok
    assert MEETING_REPORT_SCENARIO.validate(model, deck).ok
    assert trace_ids[field_path] not in owner.source_refs


def test_meeting_rejects_visible_source_projection_tamper():
    model = normalize_meeting(identity_input())
    removed = replace(
        model,
        visible_source_paths=tuple(
            path
            for path in model.visible_source_paths
            if not path.startswith("topics[0].recommendations[")
        ),
    )
    with pytest.raises(ContractError, match="visible_source"):
        plan_meeting(removed)

    raw = identity_input()
    raw["report"]["purpose"] = " \t "
    raw["source_trace"].append(
        {
            "id": "source-empty-purpose",
            "field_path": "report.purpose",
            "source_excerpt": "whitespace purpose",
            "transform": "copy",
            "verified": True,
            "missing": False,
        }
    )
    normalized = normalize_meeting(raw)
    added = replace(
        normalized,
        visible_source_paths=(
            *normalized.visible_source_paths,
            "report.purpose",
        ),
    )
    with pytest.raises(ContractError, match="visible_source"):
        plan_meeting(added)

    forged_inputs = replace(
        model,
        source_visibility_inputs=tuple(
            (path, "tampered recommendation")
            if path == "topics[0].recommendations[0]"
            else (path, value)
            for path, value in model.source_visibility_inputs
        ),
    )
    with pytest.raises(ContractError, match="source_visibility"):
        plan_meeting(forged_inputs)


@pytest.mark.parametrize(
    "changes",
    [
        {"field_path": "unrelated.fact"},
        {"verified": False},
        {"missing": True},
    ],
)
def test_meeting_rejects_source_trace_corpus_tamper_after_strict_normalization(
    changes,
):
    raw = identity_input()
    raw["source_trace"] = [
        {
            "id": "source-detail-intent",
            "field_path": "user_request",
            "source_excerpt": "请为增长议题单独生成行动页",
            "transform": "copy",
            "verified": True,
            "missing": False,
        }
    ] + [
        {
            "id": f"source-strict-{index}",
            "field_path": field_path,
            "source_excerpt": "已确认来源",
            "transform": "copy",
            "verified": True,
            "missing": False,
        }
        for index, field_path in enumerate(
            (
                "meeting.title",
                "meeting.subtitle",
                "meeting.group",
                "report.purpose",
                "topics[0].title",
                "topics[0].question",
                "topics[0].stance",
                "topics[0].recommendations",
                "topics[0].actions",
                "closing.summary",
            ),
            start=1,
        )
    ]
    model = normalize_meeting(raw, strict_trace=True)
    recommendation_index = next(
        index
        for index, trace in enumerate(model.source_trace)
        if trace.field_path == "topics[0].recommendations"
    )
    traces = list(model.source_trace)
    traces[recommendation_index] = replace(
        traces[recommendation_index],
        **changes,
    )
    forged = replace(model, source_trace=tuple(traces))

    assert model.normalization_report.ok
    with pytest.raises(ContractError, match="source_trace"):
        plan_meeting(forged)


@pytest.mark.parametrize(
    "mutate",
    [
        lambda model: object.__setattr__(model, "identity_version", None),
        lambda model: object.__setattr__(model, "deck_id", "meeting-residue"),
        lambda model: model.metadata.pop("deck_id"),
        lambda model: object.__setattr__(model, "fragment_projection", None),
    ],
)
def test_meeting_current_model_rejects_capability_deck_and_projection_residue(mutate):
    model = normalize_meeting(identity_input())
    mutate(model)

    with pytest.raises(
        ContractError, match="identity|deck_id|projection|structured|residue"
    ):
        plan_meeting(model)


@pytest.mark.parametrize(
    "mutate",
    [
        lambda model: object.__setattr__(model.topics[0], "id", "topic-residue"),
        lambda model: object.__setattr__(
            model.topics[0],
            "recommendation_items",
            (MeetingListItem(id="item-residue", text="结构化残留"),),
        ),
    ],
)
def test_legacy_planner_rejects_all_structured_residue(mutate):
    raw = identity_input()
    raw.pop("identity")
    raw["meeting"].pop("deck_id")
    raw["topics"][0].pop("id")
    raw["topics"][0]["recommendations"] = ["legacy"]
    raw["requested_detail_pages"] = []
    legacy = normalize_meeting(raw)
    mutate(legacy)

    with pytest.raises(ContractError, match="legacy|residue"):
        plan_meeting(legacy)


def test_legacy_planner_rejects_structured_detail_residue():
    raw = identity_input()
    raw.pop("identity")
    raw["meeting"].pop("deck_id")
    raw["topics"][0].pop("id")
    raw["topics"][0]["recommendations"] = ["legacy"]
    raw["requested_detail_pages"] = []
    legacy = normalize_meeting(raw)
    structured_request = normalize_meeting(identity_input()).requested_detail_pages[0]
    object.__setattr__(legacy, "requested_detail_pages", (structured_request,))

    with pytest.raises(ContractError, match="legacy|residue"):
        plan_meeting(legacy)


def test_meeting_policy_rejects_missing_and_extra_fragment_records_before_render():
    model = normalize_meeting(identity_input())
    deck = plan_meeting(model)
    empty = replace(deck.fragment_partitions, families=())
    object.__setattr__(deck, "fragment_partitions", empty)
    validate_structured_identity(deck)
    assert "meeting_structured_model_deck" in {
        issue.code for issue in MEETING_REPORT_SCENARIO.validate(model, deck).issues
    }

    extra_model = normalize_meeting(_two_topic_input())
    extra_record = next(
        record
        for record in plan_meeting(extra_model).fragment_partitions.families
        if record.base_slide_id == "topic-efficiency"
    )
    deck = plan_meeting(model)
    families = tuple(
        sorted(
            (*deck.fragment_partitions.families, extra_record),
            key=lambda item: item.base_slide_id,
        )
    )
    object.__setattr__(
        deck,
        "fragment_partitions",
        FragmentPartitions(
            version=1,
            policy_ref=deck.fragment_partitions.policy_ref,
            families=families,
        ),
    )
    validate_structured_identity(deck)
    assert "meeting_structured_model_deck" in {
        issue.code for issue in MEETING_REPORT_SCENARIO.validate(model, deck).issues
    }


def test_meeting_fragment_envelope_round_trips_exactly():
    envelope = plan_meeting(normalize_meeting(identity_input())).fragment_partitions

    assert FragmentPartitions.from_ir_dict(envelope.to_ir_dict()) == envelope


@pytest.mark.parametrize(
    ("owner", "field", "value", "path"),
    [
        ("meeting", "title", 42, "meeting.title"),
        ("report", "purpose", 42, "report.purpose"),
        ("closing", "summary", 42, "closing.summary"),
        ("topic", "question", 42, "topics[0].question"),
        ("request", "source_ref", 42, "requested_detail_pages[0].source_ref"),
    ],
)
def test_meeting_current_model_rejects_mutable_display_and_request_types(
    owner, field, value, path
):
    model = normalize_meeting(identity_input())
    target = {
        "meeting": model.meeting,
        "report": model.report,
        "closing": model.closing,
        "topic": model.topics[0],
        "request": model.requested_detail_pages[0],
    }[owner]
    object.__setattr__(target, field, value)

    with pytest.raises(
        ContractError, match=path.replace("[", r"\[").replace("]", r"\]")
    ):
        plan_meeting(model)
