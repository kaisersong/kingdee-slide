import re

import pytest
from bs4 import BeautifulSoup

from kingdee_slide.ir import Component, KingdeeDeck, Slide
from kingdee_slide.renderer.components import render_component
from kingdee_slide.renderer.html import render_deck
from kingdee_slide.renderer.styles import render_styles
from kingdee_slide.brand.contract import DEFAULT_BRAND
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


def test_standard_cover_uses_one_contained_animated_logo():
    html = render_deck(validated(sample_deck()))
    soup = BeautifulSoup(html, "html.parser")
    cover = soup.select_one('[data-role="cover"]')

    assert len(cover.select(".brand-motion")) == 1
    assert not cover.select(".brand-logo")
    assert "standard-cover" in cover.get("class", [])
    css = soup.style.get_text()
    motion_rule = re.search(r"\.brand-motion\s*\{([^}]*)\}", css)
    assert motion_rule
    assert "width: 192px" in motion_rule.group(1)
    assert "height: 108px" in motion_rule.group(1)
    assert "object-fit: contain" in motion_rule.group(1)
    assert "mix-blend-mode: screen" not in motion_rule.group(1)
    assert "inset: 0" not in motion_rule.group(1)
    assert ".cover, .closing, .section { color: white; background-size: cover;" in css


def test_meeting_cover_uses_scenario_composition_and_splits_leading_year():
    deck = sample_deck("meeting-report")
    title = "2026年金蝶中期经营大会"
    slides = (
        Slide(id="slide-01", role="cover", title=title),
        *deck.slides[1:],
    )
    metadata = {**deck.metadata, "title": title}
    rendered = render_deck(
        validated(KingdeeDeck(**{**deck.__dict__, "metadata": metadata, "slides": slides}))
    )
    cover = BeautifulSoup(rendered, "html.parser").select_one('[data-role="cover"]')

    assert cover.select_one(".meeting-cover-content")
    assert cover.select_one('[data-cover-field="year"]').get_text(strip=True) == "2026"
    assert cover.select_one('[data-cover-field="title"]').get_text(strip=True) == "金蝶中期经营大会"
    assert cover.select_one("h1.cover-title")
    assert not cover.select(".brand-motion, .brand-logo")
    assert not cover.select("[data-component-role]")
    assert ".meeting-cover-content { position: absolute; z-index: 2; top: 56px;" in rendered


@pytest.mark.parametrize(
    ("title", "metadata_update", "expected_year", "expected_title"),
    (
        ("2025年大会", {"year": "2026"}, "", "2025年大会"),
        ("2026年", {"year": "2026"}, "", "2026年"),
        ("20260周年大会", {}, "2026", "20260周年大会"),
    ),
)
def test_meeting_cover_year_split_uses_conservative_fallbacks(
    title, metadata_update, expected_year, expected_title
):
    deck = sample_deck("meeting-report")
    slides = (Slide(id="slide-01", role="cover", title=title), *deck.slides[1:])
    metadata = {**deck.metadata, **metadata_update, "title": title}
    rendered = render_deck(
        validated(KingdeeDeck(**{**deck.__dict__, "metadata": metadata, "slides": slides}))
    )
    cover = BeautifulSoup(rendered, "html.parser").select_one('[data-role="cover"]')
    year = cover.select_one('[data-cover-field="year"]')

    assert (year.get_text(strip=True) if year else "") == expected_year
    assert cover.select_one('[data-cover-field="title"]').get_text(strip=True) == expected_title


def test_meeting_cover_without_year_keeps_the_standard_meeting_title_size():
    rendered = render_deck(validated(sample_deck("meeting-report")))
    css = BeautifulSoup(rendered, "html.parser").style.get_text()
    no_year_rule = re.search(r"\.meeting-cover-no-year \.cover-title\s*\{([^}]*)\}", css)

    assert no_year_rule
    assert "font-size" not in no_year_rule.group(1)


def test_content_components_render_without_empty_grid_slots():
    html = render_deck(validated(sample_deck()))
    soup = BeautifulSoup(html, "html.parser")
    content = soup.select_one('[data-role="content"]')

    assert len(content.select("[data-component-role]")) == 2
    assert not content.select(".empty-card, [data-empty-slot]")
    assert content["data-layout"] == "two-column"


def test_six_metrics_render_as_stable_three_by_two_grid_and_size_avoids_overflow():
    component = Component(
        kind="metrics",
        data={
            "items": [
                {"label": "已签约伙伴数", "value": "30家"},
                {"label": "总订单金额", "value": "1,515万元"},
                {"label": "总收款金额", "value": "670万元"},
                {"label": "整体收款率", "value": "44.2%"},
                {"label": "正式许可开通", "value": "105个"},
                {"label": "临时许可开通", "value": "13个"},
            ]
        },
    )

    rendered = render_component(component, lambda _: "", lambda *_: ("", ""), "light")
    soup = BeautifulSoup(rendered, "html.parser")
    grid = soup.select_one(".metric-grid")
    css = render_styles(DEFAULT_BRAND)

    # `1,515万元` and `670万元` are wide enough (real rendered Microsoft YaHei
    # glyph widths measured via headless Chromium) that size-58 would overflow
    # even a 3-column metrics-count-6 grid's ~317px column once digits and
    # `,`/`万元` are accounted for correctly; the renderer must size down to
    # keep every value on one line without horizontal clipping.
    assert "metrics-count-6" in grid.get("class", [])
    assert grid["data-metric-count"] == "6"
    assert len(grid.select(".metric-value")) == 6
    assert ".metrics-count-5, .metrics-count-6 { grid-template-columns: repeat(3, minmax(0, 1fr));" in css
    assert ".metric-value { color: var(--kd-blue); font-size: inherit; line-height: 1; white-space: nowrap;" in css


def test_metric_value_avoids_overflow_prone_size_for_digit_and_percent_heavy_values():
    """Regression test for a real deck (P16): "不到1000元" was assigned
    metric-size-58 even though it measurably overflows a metrics-count-2
    column shared with a second component (headless Chromium: scrollWidth
    302px vs clientWidth 214px, i.e. ~41% wider than available space). The
    old width heuristic treated every ASCII/Latin character as narrow
    (weight 0.56), which badly undercounts digits and `%` at this font.
    """
    component = Component(
        kind="metrics",
        data={
            "items": [
                {"label": "东风康明斯AI连杆视觉质检准确率", "value": "99.5%"},
                {"label": "东风康明斯全年算力费用", "value": "不到1000元"},
            ]
        },
    )

    rendered = render_component(component, lambda _: "", lambda *_: ("", ""), "light")
    soup = BeautifulSoup(rendered, "html.parser")
    grid = soup.select_one(".metric-grid")

    # Both values must share one font-size tier per slide, and it must be
    # small enough that the widest value ("不到1000元") does not overflow.
    assert grid["data-metric-font-size"] != "58"


def test_metric_value_percent_suffix_is_not_treated_as_narrow_ascii():
    """`%` renders nearly as wide as a full CJK glyph in this font (measured
    ratio ~0.996), not as a narrow ASCII character. A value made mostly of
    `%` characters must not be under-weighted relative to an equivalent-count
    CJK value."""
    component = Component(
        kind="metrics",
        data={"items": [{"label": "示例", "value": "99.99%"}]},
    )
    rendered = render_component(component, lambda _: "", lambda *_: ("", ""), "light")
    soup = BeautifulSoup(rendered, "html.parser")
    grid = soup.select_one(".metric-grid")
    # 6 characters at ~1.0 weight each for the digits/percent mix should not
    # be treated as if it were a short, narrow ASCII string.
    assert grid["data-metric-font-size"] in {"50", "40"}


def test_bar_chart_renders_ratios_accessible_values_and_all_zero_state():
    sourced = ("src-chart",)
    chart = Component(
        kind="bar-chart",
        data={
            "unit": "家",
            "items": [
                {"label": "ISV", "value": 18, "display": "18家"},
                {"label": "渠道", "value": 9},
                {"label": "生态", "value": 0},
            ],
        },
        source_refs=sourced,
    )
    zero_chart = Component(
        kind="bar-chart",
        data={
            "unit": "家",
            "items": [
                {"label": "ISV", "value": 0},
                {"label": "渠道", "value": 0},
            ],
        },
        source_refs=sourced,
    )

    rendered = BeautifulSoup(
        render_component(chart, lambda _: "", lambda *_: ("", ""), "light"),
        "html.parser",
    )
    zero_rendered = BeautifulSoup(
        render_component(zero_chart, lambda _: "", lambda *_: ("", ""), "light"),
        "html.parser",
    )

    assert rendered.select_one(".bar-chart-list[role='img']")
    assert [item["aria-label"] for item in rendered.select("[role='listitem']")] == [
        "ISV：18家",
        "渠道：9家",
        "生态：0家",
    ]
    assert [
        fill["style"] for fill in rendered.select(".bar-chart-fill")
    ] == [
        "--bar-ratio: 100%",
        "--bar-ratio: 50%",
        "--bar-ratio: 0%",
    ]
    assert not rendered.select(".bar-chart-zero")
    assert zero_rendered.select_one(".bar-chart-zero").get_text(strip=True) == "全部为 0"


def test_donut_chart_renders_total_segments_legend_and_all_zero_state():
    sourced = ("src-collection",)
    chart = Component(
        kind="donut-chart",
        data={
            "total_label": "伙伴总数",
            "unit": "家",
            "items": [
                {"label": "全额收款", "value": 8, "display": "8家"},
                {"label": "部分收款", "value": 3, "display": "3家"},
                {"label": "低于50%", "value": 19, "display": "19家"},
            ],
        },
        source_refs=sourced,
    )
    zero_chart = Component(
        kind="donut-chart",
        data={
            "total_label": "伙伴总数",
            "unit": "家",
            "items": [
                {"label": "全额收款", "value": 0},
                {"label": "部分收款", "value": 0},
            ],
        },
        source_refs=sourced,
    )

    rendered = BeautifulSoup(
        render_component(chart, lambda _: "", lambda *_: ("", ""), "light"),
        "html.parser",
    )
    zero_rendered = BeautifulSoup(
        render_component(zero_chart, lambda _: "", lambda *_: ("", ""), "light"),
        "html.parser",
    )

    group = rendered.select_one(".donut-chart[role='group'][data-density-box]")
    plot = rendered.select_one(".donut-chart-plot[role='img']")
    assert group
    assert "全额收款：8家" in group["aria-label"]
    assert "conic-gradient(" in plot["style"]
    assert rendered.select_one(".donut-chart-total").get_text(strip=True) == "30家"
    assert rendered.select_one(".donut-chart-total-label").get_text(
        strip=True
    ) == "伙伴总数"
    assert [item["aria-label"] for item in rendered.select("[role='listitem']")] == [
        "全额收款：8家",
        "部分收款：3家",
        "低于50%：19家",
    ]
    assert zero_rendered.select_one(".donut-chart-zero").get_text(
        strip=True
    ) == "全部为 0"
    assert "conic-gradient(" not in zero_rendered.select_one(
        ".donut-chart-plot"
    )["style"]
