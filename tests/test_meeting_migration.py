from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path

import pytest
import yaml
from bs4 import BeautifulSoup

from kingdee_slide.errors import ContractError
from kingdee_slide.renderer.html import render_deck
from kingdee_slide.scenarios.meeting_report import (
    MEETING_REPORT_SCENARIO,
    build_deck,
    normalize_meeting,
    plan_meeting,
)
from kingdee_slide.validation.html import validate_html_text
from kingdee_slide.validation.ir import validate_deck_or_raise


ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples/midyear-group-report.yaml"
FIXTURE = json.loads(
    (ROOT / "tests/fixtures/meeting-legacy-plan.json").read_text(encoding="utf-8")
)
IDENTITY_FIXTURE = ROOT / "tests/fixtures/meeting-identity-v1.json"


def load_example() -> dict:
    return yaml.safe_load(EXAMPLE.read_text(encoding="utf-8"))


def test_copied_example_matches_pinned_legacy_source():
    digest = hashlib.sha256(EXAMPLE.read_bytes()).hexdigest()
    manifest = json.loads(
        (ROOT / "tests/fixtures/meeting-source-manifest.json").read_text(encoding="utf-8")
    )
    source = next(
        item for item in manifest["files"] if item["path"] == "examples/midyear-group-report.yaml"
    )

    assert digest == source["sha256"] == FIXTURE["source_example_sha256"]


def test_meeting_normalization_preserves_legacy_sample_semantics():
    model = normalize_meeting(load_example())
    expected = FIXTURE["expected"]

    assert model.normalization_report.ok
    assert model.meeting.to_dict() == expected["meeting"]
    assert model.report.to_dict() == expected["report"]
    assert [topic.question for topic in model.topics] == expected["topic_questions"]
    assert [list(topic.recommendations) for topic in model.topics] == expected[
        "topic_recommendations"
    ]
    assert model.closing.to_dict() == expected["closing"]


def test_meeting_keeps_one_primary_slide_per_topic():
    model = normalize_meeting(load_example())
    deck = plan_meeting(model)
    content = [slide for slide in deck.slides if slide.role == "content"]

    assert len(content) == len(model.topics) == 3
    assert [slide.title for slide in content] == [topic.question for topic in model.topics]


def test_meeting_does_not_create_action_metric_or_risk_pages_by_default():
    raw = {
        "meeting": {"title": "经营大会", "group": "第3组"},
        "topics": [
            {
                "title": "议题一",
                "question": "如何推进重点工作？",
                "stance": "先形成共识。",
                "recommendations": ["统一定义", "沉淀样板"],
                "actions": ["两周完成清单"],
                "metrics": ["样板客户数"],
                "risks": ["口径不一致"],
                "owners": ["经营中心"],
            }
        ],
    }
    model = normalize_meeting(raw)
    deck = plan_meeting(model)
    content = [slide for slide in deck.slides if slide.role == "content"]

    assert len(content) == 1
    assert all("detail-" not in slide.id for slide in deck.slides)
    visible = json.dumps([component.to_dict() for component in content[0].components], ensure_ascii=False)
    assert "两周完成清单" not in visible
    assert "样板客户数" not in visible
    assert "口径不一致" not in visible


def test_missing_topics_is_fatal():
    model = normalize_meeting({"topics": []})

    assert not model.normalization_report.ok
    assert "meeting_topics_missing" in model.normalization_report.codes
    with pytest.raises(ContractError, match="meeting_topics_missing"):
        plan_meeting(model)


def test_missing_recommendations_render_as_pending():
    model = normalize_meeting(
        {
            "meeting": {"title": "经营大会", "group": "第3组"},
            "topics": [{"title": "议题一", "question": "如何推进？", "stance": "先对齐。"}],
        }
    )
    deck = plan_meeting(model)
    content = next(slide for slide in deck.slides if slide.role == "content")

    assert "meeting_recommendations_missing" in model.normalization_report.codes
    assert content.components[-1].data["items"] == [{"text": "待补充：本议题建议"}]


def test_identity_absent_input_keeps_public_legacy_meeting_behavior():
    raw = json.loads(IDENTITY_FIXTURE.read_text(encoding="utf-8"))
    raw.pop("identity")
    raw["meeting"].pop("deck_id")
    raw["topics"][0].pop("id")
    raw["topics"][0]["recommendations"] = ["legacy suggestion"]
    raw["requested_detail_pages"][0] = {
        "type": "actions",
        "topic": 1,
        "source_ref": "source-detail-intent",
    }

    deck = build_deck(raw)

    assert deck.identity_version is None
    assert deck.fragment_partitions is None
    assert any(slide.id == "slide-topic-01" for slide in deck.slides)


def test_rendered_meeting_has_runtime_and_notes():
    deck = build_deck(load_example())
    validated = validate_deck_or_raise(deck, scenario=MEETING_REPORT_SCENARIO)
    html = render_deck(validated)

    assert "class SlidePresentation" in html
    assert "class PresentMode" in html
    assert "function saveFile" in html
    assert "requestFullscreen" in html
    assert "contenteditable" in html
    assert "ArrowDown" in html
    assert "data-notes=" in html


def test_meeting_generates_without_external_validator_path():
    source = "\n".join(
        path.read_text(encoding="utf-8")
        for path in (ROOT / "kingdee_slide").rglob("*.py")
    )

    assert "/Users/song/projects/slide-creator" not in source
    assert "SLIDE_CREATOR_VALIDATE" not in source


def test_legacy_example_is_auditable_but_requires_field_coverage_in_strict_mode():
    model = normalize_meeting(load_example())
    deck = plan_meeting(model)
    validated = validate_deck_or_raise(
        deck,
        scenario=MEETING_REPORT_SCENARIO,
        model=model,
    )
    html = render_deck(validated)
    html_report = validate_html_text(html, deck)

    assert model.normalization_report.ok
    assert "meeting_source_trace_uncovered" in model.normalization_report.codes
    assert validated.report.ok
    assert html_report.ok, html_report.to_dict()

    strict_model = normalize_meeting(load_example(), strict_trace=True)
    assert not strict_model.normalization_report.ok
    with pytest.raises(ContractError, match="meeting_source_trace_uncovered"):
        plan_meeting(strict_model)


def test_meeting_default_page_roles_match_legacy_contract():
    deck = build_deck(load_example())

    assert [slide.role for slide in deck.slides] == FIXTURE["expected"][
        "default_page_roles"
    ]
    assert FIXTURE["allowed_differences"]


def test_meeting_trace_preserves_each_field_qualifier_and_missing_marker():
    raw = load_example()
    raw["source_trace"][1]["qualifiers"] = ["仅限重点客户", "截至2026年中"]
    raw["source_trace"][2]["missing"] = True
    model = normalize_meeting(raw)

    trace = [item.to_dict() for item in model.source_trace]
    assert trace[1]["qualifiers"] == ["仅限重点客户", "截至2026年中"]
    assert trace[2]["missing"] is True
    assert trace[2]["verified"] is True
    assert trace[2]["field_path"] == "topics[1].question"


def test_legacy_condense_maps_to_summarize_with_legacy_trace():
    model = normalize_meeting(load_example())

    assert [trace.to_dict() for trace in model.source_trace] == FIXTURE["expected"][
        "source_trace"
    ]
    assert model.source_trace[0].transform == "summarize"
    assert model.source_trace[0].legacy_transform == "condense"


def test_missing_trace_warns_or_fails_in_strict_mode():
    raw = {
        "meeting": {"title": "经营大会", "group": "第3组"},
        "topics": [{"title": "议题一", "question": "如何推进？", "recommendations": ["先试点"]}],
    }

    relaxed = normalize_meeting(raw)
    strict = normalize_meeting(raw, strict_trace=True)

    assert relaxed.normalization_report.ok
    assert "meeting_source_trace_missing" in relaxed.normalization_report.codes
    assert not strict.normalization_report.ok


def test_detail_pages_require_source_backed_user_intent():
    raw = {
        "meeting": {"title": "经营大会", "group": "第3组"},
        "topics": [
            {
                "title": "议题一",
                "question": "如何推进？",
                "recommendations": ["先试点"],
                "actions": ["两周内完成试点"],
            }
        ],
        "source_trace": [
            {
                "id": "intent-001",
                "field_path": "user_request",
                "source_excerpt": "请为议题一单独生成行动页",
                "transform": "copy",
                "verified": True,
            }
        ],
        "requested_detail_pages": [
            {"type": "actions", "topic": 1, "source_ref": "intent-001"}
        ],
    }
    valid_model = normalize_meeting(raw)
    valid_deck = plan_meeting(valid_model)

    assert valid_model.normalization_report.ok
    assert any(slide.id == "slide-detail-actions-01" for slide in valid_deck.slides)

    invalid_raw = copy.deepcopy(raw)
    invalid_raw["requested_detail_pages"][0]["source_ref"] = "missing-intent"
    invalid_model = normalize_meeting(invalid_raw)
    assert not invalid_model.normalization_report.ok
    assert "meeting_detail_intent_invalid" in invalid_model.normalization_report.codes
    with pytest.raises(ContractError, match="meeting_detail_intent_invalid"):
        plan_meeting(invalid_model)


def test_mixed_detail_page_types_keep_independent_stable_ordinals():
    raw = {
        "meeting": {"title": "经营大会", "group": "第3组"},
        "topics": [
            {
                "title": "议题一",
                "question": "如何推进？",
                "recommendations": ["先试点"],
                "actions": ["完成试点"],
                "risks": ["口径不一致"],
            }
        ],
        "source_trace": [
            {
                "id": "intent-actions",
                "field_path": "user_request",
                "source_excerpt": "请单独生成行动页",
            },
            {
                "id": "intent-risks",
                "field_path": "user_request",
                "source_excerpt": "请单独生成风险页",
            },
        ],
        "requested_detail_pages": [
            {"type": "actions", "topic": 1, "source_ref": "intent-actions"},
            {"type": "risks", "topic": 1, "source_ref": "intent-risks"},
        ],
    }
    model = normalize_meeting(raw)
    deck = plan_meeting(model)

    assert MEETING_REPORT_SCENARIO.validate(model, deck).ok
    assert {slide.id for slide in deck.slides if slide.id.startswith("slide-detail-")} == {
        "slide-detail-actions-01",
        "slide-detail-risks-01",
    }


def test_meeting_group_survives_normalization_and_shared_cover_rendering():
    model = normalize_meeting(load_example())
    deck = plan_meeting(model)
    html = render_deck(
        validate_deck_or_raise(
            deck,
            scenario=MEETING_REPORT_SCENARIO,
            model=model,
        )
    )
    cover = BeautifulSoup(html, "html.parser").select_one('[data-role="cover"]')

    assert model.meeting.group == "第3组"
    assert deck.metadata["meeting_group"] == "第3组"
    assert cover.select_one('[data-cover-field="meeting_group"]').get_text(strip=True) == "第3组"


def test_meeting_manifest_matches_scenario_implementation():
    manifest = json.loads(
        (ROOT / "kingdee_slide/scenarios/meeting_report/manifest.json").read_text(
            encoding="utf-8"
        )
    )

    assert manifest["id"] == MEETING_REPORT_SCENARIO.id == "meeting-report"
    assert manifest["module"] == "kingdee_slide.scenarios.meeting_report"
    assert set(manifest["supported_roles"]) == {
        "cover",
        "agenda",
        "content",
        "closing",
        "legal",
    }
