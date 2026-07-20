from __future__ import annotations

import inspect
import json
import os
from pathlib import Path

import pytest
import yaml

from kingdee_slide.errors import ContractError
from kingdee_slide.ir import Component, KingdeeDeck, Slide, SourceTrace
from kingdee_slide.pipeline import generate_file, validate_artifact_file
from kingdee_slide.registry import ScenarioRegistry
from kingdee_slide.renderer.html import render_deck
from kingdee_slide.scenarios.meeting_report import (
    MEETING_REPORT_SCENARIO,
    normalize_meeting,
    plan_meeting,
)
from kingdee_slide.scenarios.standard import STANDARD_SCENARIO, build_deck
from kingdee_slide.validation.ir import validate_deck_or_raise
from kingdee_slide.validation.issues import Issue, ValidationReport


ROOT = Path(__file__).resolve().parents[1]


def minimum_standard_deck() -> KingdeeDeck:
    return KingdeeDeck(
        deck_id="review-regression",
        scenario="standard",
        metadata={"title": "年度汇报", "subtitle": "经营复盘"},
        slides=(
            Slide(id="slide-cover", role="cover", title="年度汇报"),
            Slide(id="slide-closing", role="closing", title="谢谢"),
        ),
    )


def standard_input() -> dict:
    return {
        "metadata": {"title": "年度汇报"},
        "sections": [
            {
                "title": "经营复盘",
                "slides": [
                    {
                        "title": "聚焦客户价值",
                        "components": [
                            {"kind": "statement", "data": {"text": "持续形成价值"}}
                        ],
                    }
                ],
            }
        ],
        "closing": {"title": "谢谢"},
    }


def _seal_for_transition(deck: KingdeeDeck):
    parameters = inspect.signature(validate_deck_or_raise).parameters
    if "scenario" in parameters:
        return validate_deck_or_raise(deck, scenario=STANDARD_SCENARIO)
    return validate_deck_or_raise(deck, STANDARD_SCENARIO.validate(None, deck))


def test_validated_deck_requires_scenario_object_to_execute_policy():
    assert "scenario" in inspect.signature(validate_deck_or_raise).parameters
    with pytest.raises(TypeError, match="scenario"):
        validate_deck_or_raise(minimum_standard_deck())


def test_validated_deck_is_a_snapshot_not_a_mutable_alias():
    deck = minimum_standard_deck()
    validated = _seal_for_transition(deck)
    before = render_deck(validated)

    deck.metadata["subtitle"] = "达成率 100%"
    after = render_deck(validated)

    assert after == before
    assert "达成率 100%" not in after


def test_validated_deck_rejects_scenario_identity_mismatch():
    with pytest.raises(ContractError, match="scenario"):
        validate_deck_or_raise(
            minimum_standard_deck(),
            scenario=MEETING_REPORT_SCENARIO,
        )


@pytest.mark.parametrize(
    ("kind", "data"),
    [
        ("statement", {"text": "结论", "emphasis": {"invented": True}}),
        ("bullet-list", {"items": [{"text": "行动", "invented": True}]}),
        ("info-cards", {"items": [{"title": "产品", "text": "聚焦", "invented": True}]}),
        ("metrics", {"items": [{"label": "收入", "value": "100", "invented": True}]}),
        ("comparison", {"items": [{"title": "现在", "text": "现状", "invented": True}]}),
        ("process", {"steps": [{"title": "验证", "text": "先验证", "invented": True}]}),
        ("timeline", {"items": [{"title": "七月", "text": "试点", "invented": True}]}),
        ("matrix", {"items": [{"title": "高价值", "text": "优先", "invented": True}]}),
    ],
)
def test_component_rejects_unknown_nested_fields(kind: str, data: dict):
    with pytest.raises(ContractError, match="unknown nested field"):
        Component(kind=kind, data=data)


@pytest.mark.parametrize(
    ("kind", "data"),
    [
        ("statement", {"text": ""}),
        ("bullet-list", {"items": "not-a-list"}),
        ("metrics", {"items": [{"label": "缺少数值"}]}),
        ("process", {"steps": [{"text": "缺少标题"}]}),
        ("simple-table", {"columns": ["列"], "rows": [{"not": "a row"}]}),
    ],
)
def test_component_rejects_missing_or_wrong_nested_shapes(kind: str, data: dict):
    with pytest.raises(ContractError):
        Component(kind=kind, data=data)


def test_source_trace_rejects_string_boolean_coercion():
    with pytest.raises(ContractError, match="verified must be a boolean"):
        SourceTrace.from_dict(
            {
                "id": "src-bool",
                "field_path": "topics[0].question",
                "source_excerpt": "如何推进？",
                "verified": "false",
                "missing": "false",
            }
        )


def test_meeting_manifest_uses_the_shared_runtime_contract():
    payload = json.loads(
        (ROOT / "kingdee_slide/scenarios/meeting_report/manifest.json").read_text(
            encoding="utf-8"
        )
    )
    required = {
        "id",
        "display_name",
        "version",
        "module",
        "input_schema",
        "policy_version",
        "supported_roles",
        "trigger_hints",
        "asset_packs",
    }

    assert set(payload) == required
    assert payload["policy_version"] == "1"


def test_registry_loads_and_cross_checks_scenario_manifest():
    registry = ScenarioRegistry()
    assert hasattr(registry, "register_from_manifest")
    registry.register_from_manifest(
        STANDARD_SCENARIO,
        ROOT / "kingdee_slide/scenarios/standard/manifest.json",
    )

    registered = registry.get("standard")
    assert registered.manifest.id == registered.id == STANDARD_SCENARIO.id
    assert registered.manifest.policy_version == STANDARD_SCENARIO.policy_version
    assert registered.manifest.supported_roles == STANDARD_SCENARIO.supported_roles


def test_pipeline_rejects_unknown_input_field_before_normalization(tmp_path: Path):
    source = tmp_path / "input.yaml"
    output = tmp_path / "deck.html"
    raw = standard_input()
    raw["invented_payload"] = "must fail closed"
    source.write_text(yaml.safe_dump(raw, allow_unicode=True), encoding="utf-8")

    result = generate_file(
        "standard",
        source,
        output,
        browser_runner=lambda _: ValidationReport(),
    )

    assert not result.ok
    assert "input_schema_invalid" in result.report.codes
    assert not output.exists()


def test_strict_meeting_trace_requires_every_visible_fact_to_be_covered():
    model = normalize_meeting(
        {
            "meeting": {"title": "经营大会", "group": "第3组"},
            "topics": [
                {
                    "title": "议题一",
                    "question": "如何推进？",
                    "stance": "先验证再复制。",
                    "recommendations": ["先试点", "再复盘"],
                }
            ],
            "source_trace": [
                {
                    "id": "question-only",
                    "field_path": "topics[0].question",
                    "source_excerpt": "如何推进？",
                    "verified": True,
                }
            ],
        },
        strict_trace=True,
    )

    assert not model.normalization_report.ok
    assert "meeting_source_trace_uncovered" in model.normalization_report.codes


def test_partial_meeting_trace_is_never_rendered_as_verified():
    model = normalize_meeting(
        {
            "meeting": {"title": "经营大会", "group": "第3组"},
            "topics": [
                {
                    "title": "议题一",
                    "question": "如何推进？",
                    "stance": "先验证再复制。",
                    "recommendations": ["先试点", "再复盘"],
                }
            ],
            "source_trace": [
                {
                    "id": "question-only",
                    "field_path": "topics[0].question",
                    "source_excerpt": "如何推进？",
                    "verified": True,
                }
            ],
        }
    )

    validated = validate_deck_or_raise(
        plan_meeting(model),
        scenario=MEETING_REPORT_SCENARIO,
        model=model,
    )

    assert 'data-source-trace-status="unverified"' in render_deck(validated)


@pytest.mark.parametrize(
    "excerpt",
    [
        "请不要单独生成行动页",
        "取消之前生成行动页的请求",
        "如果后续需要，再生成行动页",
        "有人说请单独生成行动页",
        "请单独生成行动页和风险页",
    ],
)
def test_meeting_detail_page_intent_fails_closed_for_non_positive_requests(excerpt: str):
    model = normalize_meeting(
        {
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
                    "source_excerpt": excerpt,
                    "verified": True,
                }
            ],
            "requested_detail_pages": [
                {"type": "actions", "topic": 1, "source_ref": "intent-001"}
            ],
        }
    )

    assert not model.normalization_report.ok
    assert model.requested_detail_pages == ()


def test_meeting_missing_material_never_claims_consensus_or_conclusion():
    model = normalize_meeting(
        {
            "meeting": {"title": "经营大会"},
            "topics": [{"title": "议题一", "question": "如何推进？"}],
        }
    )
    deck = plan_meeting(model)
    visible = json.dumps(deck.to_dict(), ensure_ascii=False)

    assert "形成共识" not in visible
    assert "形成会议结论" not in visible
    assert "待补充：会议总结" in visible


def test_meeting_topic_title_is_visible_in_rendered_content():
    model = normalize_meeting(
        {
            "meeting": {"title": "经营大会", "group": "第3组"},
            "topics": [
                {
                    "title": "议题一：增长路径",
                    "question": "如何推进？",
                    "recommendations": ["先试点"],
                }
            ],
        }
    )
    deck = plan_meeting(model)
    parameters = inspect.signature(validate_deck_or_raise).parameters
    if "scenario" in parameters:
        validated = validate_deck_or_raise(
            deck,
            scenario=MEETING_REPORT_SCENARIO,
            model=model,
        )
    else:
        validated = validate_deck_or_raise(
            deck,
            MEETING_REPORT_SCENARIO.validate(model, deck),
        )

    html = render_deck(validated)

    assert (
        '<div class="page-kicker editable" data-type-role="label">'
        "议题一：增长路径</div>"
    ) in html


def test_standard_planner_uses_shared_character_budget_for_splitting():
    raw = standard_input()
    raw["sections"][0]["slides"][0]["components"] = [
        {
            "kind": "bullet-list",
            "data": {
                "items": [
                    {"text": f"事项{index}：" + "需要保留的事实文本" * 24}
                    for index in range(4)
                ]
            },
        }
    ]

    deck = build_deck(raw)
    content = [slide for slide in deck.slides if slide.role == "content"]

    assert len(content) >= 2


def test_meeting_planner_uses_shared_character_budget_for_splitting():
    model = normalize_meeting(
        {
            "meeting": {"title": "经营大会", "group": "第3组"},
            "topics": [
                {
                    "title": "议题一",
                    "question": "如何推进？",
                    "recommendations": [
                        f"建议{index}：" + "需要保留的事实文本" * 24
                        for index in range(4)
                    ],
                }
            ],
        }
    )

    deck = plan_meeting(model)
    content = [slide for slide in deck.slides if slide.role == "content"]

    assert len(content) >= 2


def test_output_and_report_alias_never_replaces_last_successful_html(tmp_path: Path):
    source = tmp_path / "input.yaml"
    output = tmp_path / "deck.html"
    source.write_text(
        yaml.safe_dump(standard_input(), allow_unicode=True),
        encoding="utf-8",
    )
    output.write_text("LAST SUCCESSFUL HTML", encoding="utf-8")

    result = generate_file(
        "standard",
        source,
        output,
        report_path=output,
        browser_runner=lambda _: ValidationReport(
            (Issue("browser_overflow", "forced geometry failure"),)
        ),
    )

    assert not result.ok
    assert "path_alias" in result.report.codes
    assert output.read_text(encoding="utf-8") == "LAST SUCCESSFUL HTML"


def test_hardlinked_output_and_report_alias_is_rejected(tmp_path: Path):
    source = tmp_path / "input.yaml"
    output = tmp_path / "deck.html"
    report = tmp_path / "deck.report.json"
    source.write_text(
        yaml.safe_dump(standard_input(), allow_unicode=True),
        encoding="utf-8",
    )
    output.write_text("LAST SUCCESSFUL HTML", encoding="utf-8")
    os.link(output, report)

    result = generate_file(
        "standard",
        source,
        output,
        report_path=report,
        browser_runner=lambda _: ValidationReport(),
    )

    assert not result.ok
    assert "path_alias" in result.report.codes
    assert output.read_text(encoding="utf-8") == "LAST SUCCESSFUL HTML"


def test_validate_report_cannot_alias_the_artifact(tmp_path: Path):
    source = tmp_path / "input.yaml"
    artifact = tmp_path / "deck.html"
    source.write_text(
        yaml.safe_dump(standard_input(), allow_unicode=True), encoding="utf-8"
    )
    generated = generate_file(
        "standard",
        source,
        artifact,
        browser_runner=lambda _: ValidationReport(),
    )
    assert generated.ok
    original = artifact.read_text(encoding="utf-8")

    result = validate_artifact_file(
        artifact,
        report_path=artifact,
        browser_runner=lambda _: ValidationReport(),
    )

    assert not result.ok
    assert "path_alias" in result.report.codes
    assert artifact.read_text(encoding="utf-8") == original
