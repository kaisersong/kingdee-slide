import json
from pathlib import Path

from kingdee_slide.renderer.html import render_deck
from kingdee_slide.scenarios.standard import STANDARD_SCENARIO, build_deck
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
    assert set(manifest["supported_roles"]) == {"cover", "agenda", "section", "content", "closing"}


def test_standard_deck_renders_through_shared_validator_and_renderer():
    deck = build_deck(standard_input())
    html = render_deck(validate_deck_or_raise(deck, STANDARD_SCENARIO.validate(None, deck)))

    assert 'data-scenario="standard"' in html
    assert "增长来自三大战役" in html
    assert 'data-component-role="metrics"' in html
