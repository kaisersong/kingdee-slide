from bs4 import BeautifulSoup

from kingdee_slide.ir import Component, KingdeeDeck, Slide
from kingdee_slide.renderer.html import render_deck
from kingdee_slide.scenarios.standard import STANDARD_SCENARIO
from kingdee_slide.validation.brand import validate_brand_html
from kingdee_slide.validation.ir import validate_deck, validate_deck_or_raise


def _deck(*slides, classification="04-internal"):
    return KingdeeDeck(
        deck_id="group-contract",
        scenario="standard",
        metadata={
            "title": "集团合同测试",
            "brand_profile": "group-standard-2024",
            "classification": classification,
            "_classification_source": "explicit",
        },
        slides=tuple(slides),
    )


def _rendered_component_html():
    deck = _deck(
        Slide(id="cover", role="cover", title="集团合同测试"),
        Slide(
            id="content",
            role="content",
            title="组件文本角色完整",
            components=(
                Component(kind="statement", data={"text": "结论"}),
                Component(
                    kind="metrics",
                    data={"items": [{"label": "客户覆盖", "value": "72"}]},
                ),
            ),
        ),
        Slide(id="closing", role="closing", title="谢谢"),
    )
    return render_deck(validate_deck_or_raise(deck, scenario=STANDARD_SCENARIO))


def test_legal_role_is_valid_only_after_closing_and_only_as_terminal_page():
    valid = _deck(
        Slide(id="cover", role="cover", title="集团合同测试"),
        Slide(id="closing", role="closing", title="谢谢"),
        Slide(id="legal", role="legal", title="法律声明"),
    )
    assert validate_deck(valid).ok

    wrong_previous = _deck(
        Slide(id="cover", role="cover", title="集团合同测试"),
        Slide(id="legal", role="legal", title="法律声明"),
    )
    assert "legal_previous_role" in validate_deck(wrong_previous).codes

    not_terminal = _deck(
        Slide(id="cover", role="cover", title="集团合同测试"),
        Slide(id="legal", role="legal", title="法律声明"),
        Slide(id="closing", role="closing", title="谢谢"),
    )
    assert "legal_not_terminal" in validate_deck(not_terminal).codes


def test_legal_page_rejects_components_and_duplicates():
    with_component = _deck(
        Slide(id="cover", role="cover", title="集团合同测试"),
        Slide(id="closing", role="closing", title="谢谢"),
        Slide(
            id="legal",
            role="legal",
            title="法律声明",
            components=(Component(kind="statement", data={"text": "不得出现"}),),
        ),
    )
    assert "legal_components" in validate_deck(with_component).codes

    duplicate = _deck(
        Slide(id="cover", role="cover", title="集团合同测试"),
        Slide(id="closing", role="closing", title="谢谢"),
        Slide(id="legal-1", role="legal", title="法律声明"),
        Slide(id="legal-2", role="legal", title="法律声明"),
    )
    assert "legal_duplicate" in validate_deck(duplicate).codes


def test_renderer_marks_every_visible_component_text_with_closed_type_roles():
    soup = BeautifulSoup(_rendered_component_html(), "html.parser")
    visible = soup.select("[data-component-role] .editable")

    assert visible
    assert all(node.has_attr("data-type-role") for node in visible)
    assert {node["data-type-role"] for node in visible}.issubset(
        {"body", "heading", "caption", "label"}
    )
    assert soup.select_one(".statement-text")["data-type-role"] == "body"
    assert soup.select_one(".metric-label")["data-type-role"] == "body"


def test_static_brand_validation_rejects_missing_and_unknown_type_roles():
    html = _rendered_component_html()
    missing = html.replace(' data-type-role="body"', "", 1)
    unknown = html.replace('data-type-role="body"', 'data-type-role="microcopy"', 1)

    assert "type_role_missing" in validate_brand_html(missing).codes
    assert "type_role_unknown" in validate_brand_html(unknown).codes


def test_static_brand_validation_rejects_legal_role_outside_legal_page():
    html = _rendered_component_html().replace(
        'data-type-role="body"',
        'data-type-role="legal"',
        1,
    )

    assert "type_role_legal_scope" in validate_brand_html(html).codes


def test_title_terminal_punctuation_is_warning_except_question_or_exclamation():
    warning_deck = _deck(
        Slide(id="cover", role="cover", title="集团合同测试"),
        Slide(id="content", role="content", title="为什么要升级。"),
        Slide(id="closing", role="closing", title="谢谢"),
    )
    allowed_deck = _deck(
        Slide(id="cover", role="cover", title="集团合同测试"),
        Slide(id="content", role="content", title="为什么要升级？"),
        Slide(id="closing", role="closing", title="谢谢"),
    )

    warning = validate_deck(warning_deck)
    assert "title_terminal_punctuation" in warning.codes
    assert all(issue.severity == "warning" for issue in warning.issues)
    assert "title_terminal_punctuation" not in validate_deck(allowed_deck).codes


def test_footer_uses_classification_and_page_number_without_slide_id():
    soup = BeautifulSoup(_rendered_component_html(), "html.parser")
    footer = soup.select_one('[data-role="content"] .page-footer')
    text = footer.get_text(" ", strip=True)

    assert "content" not in text
    assert "④ 内部公开 请勿外传" in text
    assert "02 / 03" in text


def test_dark_surface_requires_dark_icon_variant():
    html = _rendered_component_html().replace(
        'data-surface="light"',
        'data-surface="dark"',
        1,
    ).replace(
        'data-component-role="statement"',
        'data-component-role="statement" data-icon-variant="light"',
        1,
    )

    assert "dark_surface_icon_variant" in validate_brand_html(html).codes
