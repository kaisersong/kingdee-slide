import re

import pytest
from bs4 import BeautifulSoup

from kingdee_slide.ir import Component, KingdeeDeck, Slide
from kingdee_slide.renderer.html import render_deck
from kingdee_slide.scenarios.meeting_report import MEETING_REPORT_SCENARIO
from kingdee_slide.scenarios.standard import STANDARD_SCENARIO
from kingdee_slide.validation.ir import validate_deck_or_raise


def sample_deck(scenario="standard"):
    return KingdeeDeck(
        deck_id="demo",
        scenario=scenario,
        metadata={
            "title": "增长来自聚焦",
            "subtitle": "2026 中期述职",
            "speaker": "汇报人",
            "department": "AI 原生业务部",
            "meeting_group": "第3组" if scenario == "meeting-report" else "",
            "edition": "第12届" if scenario == "meeting-report" else "",
            "date_location": "2026.07 · 深圳",
            "confidentiality": "内部资料",
        },
        slides=(
            Slide(id="slide-01", role="cover", title="增长来自聚焦"),
            Slide(
                id="slide-02",
                role="content",
                title="聚焦带来确定性增长",
                components=(
                    Component(
                        kind="metrics",
                        data={"items": [{"label": "达成率", "value": "100%"}]},
                    ),
                    Component(
                        kind="statement",
                        data={"text": "以客户价值为主线"},
                    ),
                ),
                notes="说明增长口径",
            ),
            Slide(id="slide-03", role="closing", title="谢谢"),
        ),
    )


def validated(deck):
    scenario = (
        MEETING_REPORT_SCENARIO
        if deck.scenario == "meeting-report"
        else STANDARD_SCENARIO
    )
    return validate_deck_or_raise(deck, scenario=scenario)


def test_renderer_rejects_unvalidated_deck():
    with pytest.raises(TypeError, match="ValidatedDeck"):
        render_deck(sample_deck())


def test_renderer_emits_one_self_contained_document():
    html = render_deck(validated(sample_deck()))
    soup = BeautifulSoup(html, "html.parser")

    assert len(soup.select("html")) == 1
    assert len(soup.select("section.slide")) == 3
    assert soup.body["data-preset"] == "Kingdee"
    assert soup.body["data-scenario"] == "standard"
    assert not soup.select('script[src], link[rel="stylesheet"]')
    assert not re.search(r'(?:src|href)="https?://', html)
    assert "data:image/" in html


def test_renderer_declares_yahei_before_fallback_fonts():
    html = render_deck(validated(sample_deck()))
    compact = html.replace(" ", "").replace("\n", "")
    assert 'font-family:"MicrosoftYaHei","微软雅黑"' in compact
    css = BeautifulSoup(html, "html.parser").style.get_text()
    assert "vw" not in css


def test_renderer_escapes_component_text_and_marks_roles():
    deck = sample_deck()
    unsafe = Component(kind="statement", data={"text": "<b>不是 HTML</b>"})
    content = deck.slides[1]
    slides = (deck.slides[0], Slide(**{**content.__dict__, "components": (unsafe,)}), deck.slides[2])
    html = render_deck(validated(KingdeeDeck(**{**deck.__dict__, "slides": slides})))

    assert "&lt;b&gt;不是 HTML&lt;/b&gt;" in html
    component = BeautifulSoup(html, "html.parser").select_one(
        '[data-component-role="statement"]'
    )
    assert component is not None
    assert {"component", "statement"}.issubset(component.get("class", []))
    assert component.has_attr("data-density-box")


def test_meeting_group_uses_shared_cover_identity_slot():
    html = render_deck(validated(sample_deck("meeting-report")))
    soup = BeautifulSoup(html, "html.parser")
    cover = soup.select_one('[data-role="cover"]')

    assert cover.select_one('[data-cover-field="meeting_group"]').get_text(strip=True) == "第3组"
    assert cover.select_one('[data-cover-field="edition"]').get_text(strip=True) == "第12届"
    assert "meeting-cover" in cover.get("class", [])


def test_content_components_render_without_empty_grid_slots():
    html = render_deck(validated(sample_deck()))
    soup = BeautifulSoup(html, "html.parser")
    content = soup.select_one('[data-role="content"]')

    assert len(content.select("[data-component-role]")) == 2
    assert not content.select(".empty-card, [data-empty-slot]")
    assert content["data-layout"] == "two-column"
