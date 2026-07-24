from bs4 import BeautifulSoup

from kingdee_slide.renderer.html import render_deck
from kingdee_slide.renderer.styles import render_styles
from kingdee_slide.brand.contract import DEFAULT_BRAND
from kingdee_slide.scenarios.meeting_report import build_deck as build_meeting_deck
from kingdee_slide.scenarios.standard import STANDARD_SCENARIO, build_deck
from kingdee_slide.validation.ir import validate_deck_or_raise


def _standard_input(**overrides):
    raw = {
        "metadata": {"title": "集团模板验收"},
        "sections": [
            {
                "title": "核心能力",
                "slides": [
                    {
                        "title": "AI 能力形成规模化支撑",
                        "layout": "media-right",
                        "components": [
                            {
                                "kind": "icon-feature-list",
                                "data": {
                                    "items": [
                                        {
                                            "icon": "artificial-intelligence",
                                            "title": "人工智能",
                                            "text": "以统一能力支撑业务创新",
                                        }
                                    ]
                                },
                            }
                        ],
                    }
                ],
            }
        ],
        "closing": {"title": "谢谢"},
        "legal": True,
    }
    raw.update(overrides)
    return raw


def _meeting_input():
    return {
        "meeting": {"title": "经营会议", "group": "第一组"},
        "topics": [
            {
                "title": "议题一",
                "question": "如何形成规模化增长？",
                "recommendations": ["聚焦价值场景"],
            }
        ],
    }


def test_new_standard_generation_defaults_to_group_profile_and_classification():
    deck = build_deck(_standard_input())

    assert deck.metadata["brand_profile"] == "group-standard-2024"
    assert deck.metadata["classification"] == "04-internal"
    assert deck.metadata["_classification_source"] == "default"
    assert next(slide for slide in deck.slides if slide.role == "content").layout == "media-right"
    assert [slide.role for slide in deck.slides[-2:]] == ["closing", "legal"]


def test_group_standard_omitted_legal_defaults_to_terminal_legal_page():
    raw = _standard_input()
    raw.pop("legal")

    deck = build_deck(raw)

    assert [slide.role for slide in deck.slides[-2:]] == ["closing", "legal"]


def test_group_standard_explicit_false_and_v1_omission_do_not_add_legal_page():
    explicit_false = build_deck(_standard_input(legal=False))
    v1_raw = _standard_input()
    v1_raw.pop("legal")
    v1_raw["metadata"]["brand_profile"] = "kingdee-standard-v1"
    v1_omitted = build_deck(v1_raw)

    assert explicit_false.slides[-1].role == "closing"
    assert v1_omitted.slides[-1].role == "closing"


def test_standard_can_explicitly_fall_back_to_v1_without_legal_page():
    raw = _standard_input(legal=False)
    raw["metadata"]["brand_profile"] = "kingdee-standard-v1"
    deck = build_deck(raw)

    assert deck.metadata["brand_profile"] == "kingdee-standard-v1"
    assert deck.slides[-1].role == "closing"


def test_meeting_generation_uses_group_profile_and_structured_classification():
    deck = build_meeting_deck(_meeting_input())

    assert deck.metadata["brand_profile"] == "group-standard-2024"
    assert deck.metadata["classification"] == "04-internal"
    assert deck.metadata["_classification_source"] == "default"


def test_group_html_declares_profile_and_renders_legal_as_terminal_page():
    deck = build_deck(_standard_input())
    html = render_deck(validate_deck_or_raise(deck, scenario=STANDARD_SCENARIO))
    soup = BeautifulSoup(html, "html.parser")

    assert soup.body["data-brand-contract"] == "group-standard-2024"
    assert soup.select("section.slide")[-1]["data-role"] == "legal"
    assert "Claim of Confidential" in soup.select("section.slide")[-1].get_text(" ", strip=True)


def test_group_standard_closing_is_template_only_and_keeps_shared_footer():
    deck = build_deck(_standard_input())
    html = render_deck(validate_deck_or_raise(deck, scenario=STANDARD_SCENARIO))
    closing = BeautifulSoup(html, "html.parser").select_one('[data-role="closing"]')

    assert closing["role"] == "img"
    assert closing["aria-label"] == "致谢页"
    assert closing.select_one(".closing-wordmark")
    assert closing.select_one(".page-footer")
    assert not closing.select(".closing-content, .closing-title, .closing-subtitle")
    footer_text = closing.select_one(".page-footer").get_text(" ", strip=True)
    assert "© 1993-2026 金蝶国际软件集团有限公司" in footer_text
    assert "内部公开 请勿外传" in footer_text


def test_v1_standard_closing_keeps_legacy_title_content():
    raw = _standard_input(legal=False)
    raw["metadata"]["brand_profile"] = "kingdee-standard-v1"
    raw["sections"][0]["slides"][0]["layout"] = "wide"
    raw["sections"][0]["slides"][0]["components"] = [
        {"kind": "statement", "data": {"text": "兼容性内容"}}
    ]
    deck = build_deck(raw)
    html = render_deck(validate_deck_or_raise(deck, scenario=STANDARD_SCENARIO))
    closing = BeautifulSoup(html, "html.parser").select_one('[data-role="closing"]')

    assert closing.select_one(".closing-content")
    assert closing.select_one(".closing-title").get_text(strip=True) == "谢谢"


def test_public_group_html_omits_internal_classification_copy():
    raw = _standard_input()
    raw["metadata"]["classification"] = "public"
    deck = build_deck(raw)
    html = render_deck(validate_deck_or_raise(deck, scenario=STANDARD_SCENARIO))

    assert "内部公开 请勿外传" not in html
    assert "Claim of Confidential" not in html
    assert "商标" in html


def test_group_image_layouts_are_preserved_by_standard_planner():
    for layout in ("image-grid", "image-mosaic", "media-left", "media-right"):
        raw = _standard_input()
        raw["sections"][0]["slides"][0]["layout"] = layout

        deck = build_deck(raw)

        content = next(slide for slide in deck.slides if slide.role == "content")
        assert content.layout == layout


def test_group_media_and_mosaic_layout_css_places_images_by_layout_role():
    css = render_styles(DEFAULT_BRAND)

    assert '[data-layout="media-left"] .image { order: -1; }' in css
    assert '[data-layout="media-right"] .image { order: 2; }' in css
    assert (
        '.content-area[data-layout="image-mosaic"] { grid-template-columns: '
        'minmax(0, 1.25fr) minmax(0, .75fr); grid-template-rows: '
        'repeat(2, minmax(0, 1fr)); }'
    ) in css
    assert (
        '.content-area[data-layout="image-mosaic"] .image:first-child '
        '{ grid-row: 1 / span 2; }'
    ) in css


def test_group_eight_row_table_stays_on_one_page_without_continuation():
    raw = _standard_input()
    raw["sections"][0]["slides"] = [
        {
            "title": "八项经营动作",
            "layout": "wide",
            "components": [
                {
                    "kind": "simple-table",
                    "data": {
                        "columns": ["动作", "责任"],
                        "rows": [[f"动作 {index}", "业务部门"] for index in range(1, 9)],
                    },
                }
            ],
        }
    ]

    deck = build_deck(raw)
    content = [slide for slide in deck.slides if slide.role == "content"]

    assert [slide.title for slide in content] == ["八项经营动作"]
    assert len(content[0].components[0].data["rows"]) == 8
    assert content[0].components[0].data["columns"] == ["动作", "责任"]


def test_group_nine_row_table_splits_as_eight_plus_one_and_keeps_columns():
    raw = _standard_input()
    raw["sections"][0]["slides"] = [
        {
            "title": "九项经营动作",
            "layout": "wide",
            "components": [
                {
                    "kind": "simple-table",
                    "data": {
                        "columns": ["动作", "责任"],
                        "rows": [[f"动作 {index}", "业务部门"] for index in range(1, 10)],
                    },
                }
            ],
        }
    ]

    deck = build_deck(raw)
    content = [slide for slide in deck.slides if slide.role == "content"]

    assert [slide.title for slide in content] == ["九项经营动作", "九项经营动作（续）"]
    assert [len(slide.components[0].data["rows"]) for slide in content] == [8, 1]
    assert all(
        slide.components[0].data["columns"] == ["动作", "责任"]
        for slide in content
    )


def test_group_icon_feature_items_split_before_shrinking():
    raw = _standard_input()
    raw["sections"][0]["slides"][0]["components"][0]["data"]["items"] = [
        {
            "icon": "artificial-intelligence",
            "title": f"能力 {index}",
            "text": "以统一能力支撑业务创新",
        }
        for index in range(1, 8)
    ]

    deck = build_deck(raw)
    content = [slide for slide in deck.slides if slide.role == "content"]

    assert [len(slide.components[0].data["items"]) for slide in content] == [6, 1]
