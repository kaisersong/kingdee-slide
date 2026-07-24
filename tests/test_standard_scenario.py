import json
from dataclasses import replace
from pathlib import Path

from kingdee_slide.renderer.html import render_deck
from kingdee_slide.scenarios.standard import STANDARD_SCENARIO, build_deck
from kingdee_slide.scenarios.standard.normalize import normalize_standard
from kingdee_slide.validation.ir import validate_deck_or_raise


ROOT = Path(__file__).resolve().parents[1]


def standard_input(section_count=2):
    sections = [
        {
            "title": "上半年结果",
            "slides": [
                {
                    "title": "订阅收款达标，AI 套件保持增长",
                    "components": [
                        {
                            "kind": "metrics",
                            "data": {
                                "items": [
                                    {"label": "达成率", "value": "100%"},
                                    {"label": "示例增速", "value": "35%"},
                                ]
                            },
                        }
                    ],
                }
            ],
        },
        {
            "title": "下半年重点",
            "slides": [
                {
                    "title": "聚焦客户价值与规模复制",
                    "components": [
                        {"kind": "statement", "data": {"text": "聚焦三项任务"}}
                    ],
                }
            ],
        },
    ]
    return {
        "metadata": {
            "title": "增长来自三大战役",
            "subtitle": "2026 中期述职",
            "department": "AI 原生业务与赋能部",
            "speaker": "示例汇报人",
            "date_location": "2026.07 · 深圳",
            "confidentiality": "内部资料",
        },
        "sections": sections[:section_count],
        "closing": {"title": "谢谢", "subtitle": "共创 AI 原生管理新世界"},
        "legal": False,
    }


def test_standard_scenario_builds_role_correct_deck():
    deck = build_deck(standard_input())

    assert [slide.role for slide in deck.slides] == [
        "cover",
        "agenda",
        "section",
        "content",
        "section",
        "content",
        "closing",
    ]
    assert not deck.slides[0].components
    assert deck.slides[3].components[0].kind == "metrics"
    assert STANDARD_SCENARIO.validate(None, deck).ok


def test_one_section_omits_agenda():
    deck = build_deck(standard_input(section_count=1))
    assert [slide.role for slide in deck.slides] == ["cover", "section", "content", "closing"]


def test_sparse_two_items_use_wide_readable_layout_without_empty_slots():
    raw = standard_input(section_count=1)
    raw["sections"][0]["slides"][0]["components"] = [
        {
            "kind": "bullet-list",
            "data": {"items": [{"text": "观点一"}, {"text": "观点二"}]},
        }
    ]
    deck = build_deck(raw)
    content = next(slide for slide in deck.slides if slide.role == "content")

    assert content.layout == "wide"
    assert len(content.components[0].data["items"]) == 2


def test_single_info_cards_component_normalizes_multicolumn_layout_to_wide():
    for requested_layout in ("two-column", "grid"):
        raw = standard_input(section_count=1)
        raw["sections"][0]["slides"][0] = {
            "title": "灵基覆盖企业核心业务场景",
            "layout": requested_layout,
            "components": [
                {
                    "kind": "info-cards",
                    "data": {
                        "items": [
                            {"title": "财务分析", "text": "支持即时问数与深度归因"},
                            {"title": "费用报销", "text": "专注日常费用与差旅报销"},
                            {"title": "合同处理", "text": "覆盖合同流程处理"},
                            {"title": "文档与开发", "text": "支持文档创建与软件开发"},
                        ]
                    },
                }
            ],
        }

        deck = build_deck(raw)
        content = next(slide for slide in deck.slides if slide.role == "content")

        assert content.layout == "wide"


def test_standard_policy_rejects_single_component_multicolumn_ir():
    deck = build_deck(standard_input(section_count=1))
    malformed = replace(
        deck,
        slides=tuple(
            replace(slide, layout="two-column") if slide.role == "content" else slide
            for slide in deck.slides
        ),
    )

    report = STANDARD_SCENARIO.validate(None, malformed)

    assert "standard_content_layout_empty_slot" in report.codes


def test_dense_list_splits_before_type_would_shrink():
    raw = standard_input(section_count=1)
    raw["sections"][0]["slides"][0]["components"] = [
        {
            "kind": "bullet-list",
            "data": {
                "items": [
                    {"text": f"第 {index} 项较长的来源事实，用于验证拆页而不是缩小字号"}
                    for index in range(1, 10)
                ]
            },
        }
    ]
    deck = build_deck(raw)
    contents = [slide for slide in deck.slides if slide.role == "content"]

    assert len(contents) == 2
    assert [len(slide.components[0].data["items"]) for slide in contents] == [6, 3]
    assert all(slide.layout == "wide" for slide in contents)


def test_closing_never_inherits_final_metrics():
    deck = build_deck(standard_input(section_count=1))
    assert deck.slides[-1].role == "closing"
    assert deck.slides[-1].components == ()


def test_standard_manifest_matches_scenario_implementation():
    path = ROOT / "kingdee_slide/scenarios/standard/manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))

    assert manifest["id"] == STANDARD_SCENARIO.id == "standard"
    assert manifest["module"] == "kingdee_slide.scenarios.standard"
    assert set(manifest["supported_roles"]) == {
        "cover",
        "agenda",
        "section",
        "content",
        "closing",
        "legal",
    }


def test_standard_deck_renders_through_shared_validator_and_renderer():
    deck = build_deck(standard_input())
    html = render_deck(validate_deck_or_raise(deck, scenario=STANDARD_SCENARIO))

    assert 'data-scenario="standard"' in html
    assert "增长来自三大战役" in html
    assert 'data-component-role="metrics"' in html


def test_standard_legacy_condense_maps_to_canonical_trace():
    raw = standard_input(section_count=1)
    raw["source_trace"] = [
        {
            "id": "src-legacy",
            "field_path": "sections[0].slides[0]",
            "source_excerpt": "旧版标准场景来源摘要。",
            "transform": "condense",
        }
    ]

    model = normalize_standard(raw)

    assert model.source_trace[0].transform == "summarize"
    assert model.source_trace[0].legacy_transform == "condense"
