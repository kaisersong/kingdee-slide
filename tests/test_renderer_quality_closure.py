from __future__ import annotations

from pathlib import Path

from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright

from kingdee_slide.ir import Component, KingdeeDeck, Slide
from kingdee_slide.pipeline import (
    GEOMETRY_RETRY_CODES,
    _geometry_retry_targets,
)
from kingdee_slide.renderer.components import render_component
from kingdee_slide.renderer.html import render_deck
from kingdee_slide.scenarios.standard import STANDARD_SCENARIO
from kingdee_slide.validation.browser import run_browser_qa
from kingdee_slide.validation.ir import validate_deck_or_raise
from kingdee_slide.validation.issues import Issue, ValidationReport


def _long_deck() -> KingdeeDeck:
    slides: list[Slide] = [
        Slide(id="slide-01", role="cover", title="AI 办公平台"),
        Slide(
            id="slide-02",
            role="agenda",
            title="目录",
            subtitle="第一章\n第二章\n第三章",
        ),
    ]
    section_pages = {3: "第一章", 11: "第二章", 21: "第三章"}
    for page in range(3, 31):
        if page in section_pages:
            slides.append(
                Slide(
                    id=f"slide-{page:02d}",
                    role="section",
                    title=section_pages[page],
                )
            )
        else:
            slides.append(
                Slide(
                    id=f"slide-{page:02d}",
                    role="content",
                    title=f"内容页 {page:02d}",
                    components=(
                        Component(
                            kind="statement",
                            data={"text": f"第 {page:02d} 页的唯一主张"},
                        ),
                    ),
                )
            )
    slides.append(Slide(id="slide-31", role="closing", title="谢谢"))
    return KingdeeDeck(
        deck_id="renderer-quality-closure",
        scenario="standard",
        metadata={
            "title": "AI 办公平台",
            "classification": "04-internal",
        },
        slides=tuple(slides),
    )


def _render_long_deck() -> str:
    validated = validate_deck_or_raise(
        _long_deck(),
        scenario=STANDARD_SCENARIO,
    )
    return render_deck(validated)


def test_section_label_uses_section_ordinal_while_footer_uses_global_page_number():
    soup = BeautifulSoup(_render_long_deck(), "html.parser")
    sections = soup.select('[data-role="section"]')

    assert [
        section.select_one(".section-number").get_text(" ", strip=True)
        for section in sections
    ] == ["SECTION 01", "SECTION 02", "SECTION 03"]
    assert [
        section.select(".page-footer span")[-1]
        .get_text(" ", strip=True)
        .endswith(page_number)
        for section, page_number in zip(
            sections,
            ("03 / 31", "11 / 31", "21 / 31"),
        )
    ] == [True, True, True]


def test_bullet_list_wrapper_and_inner_list_do_not_reuse_the_same_class():
    rendered = render_component(
        Component(
            kind="bullet-list",
            data={"items": [{"text": "第一项"}, {"text": "第二项"}]},
        ),
        lambda _: "",
        lambda *_: ("", ""),
        "light",
    )
    wrapper = BeautifulSoup(rendered, "html.parser").select_one(
        '[data-component-role="bullet-list"]'
    )

    assert "bullet-list" in wrapper.get("class", [])
    assert wrapper.select_one(":scope > .bullet-list-items")
    assert not wrapper.select_one(":scope > .bullet-list")


def test_quote_wrapper_and_inner_figure_do_not_reuse_the_same_class():
    rendered = render_component(
        Component(
            kind="quote",
            data={"text": "平台先统一上下文，再放大智能价值", "attribution": "材料原文"},
        ),
        lambda _: "",
        lambda *_: ("", ""),
        "light",
    )
    wrapper = BeautifulSoup(rendered, "html.parser").select_one(
        '[data-component-role="quote"]'
    )

    assert "quote" in wrapper.get("class", [])
    assert wrapper.select_one(":scope > .quote-body")
    assert not wrapper.select_one(":scope > .quote")


def test_long_deck_navigation_uses_a_hidden_accessible_window(tmp_path: Path):
    output = tmp_path / "long-deck.html"
    output.write_text(_render_long_deck(), encoding="utf-8")

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1280, "height": 720})
        page.goto(output.as_uri())
        page.wait_for_function(
            "() => document.querySelectorAll('.nav-dot').length === 31"
        )
        page.evaluate("window.kingdee.slides.show(15)")
        dots = page.locator(".nav-dot").evaluate_all(
            """nodes => nodes.map((node, index) => ({
                index,
                hidden: node.hidden,
                current: node.getAttribute('aria-current'),
                label: node.getAttribute('aria-label')
            }))"""
        )
        ellipses = page.locator(".nav-ellipsis").evaluate_all(
            """nodes => nodes.map(node => ({
                tag: node.tagName,
                hidden: node.getAttribute('aria-hidden')
            }))"""
        )
        browser.close()

    assert [dot["index"] for dot in dots if not dot["hidden"]] == [
        0,
        13,
        14,
        15,
        16,
        17,
        30,
    ]
    assert [
        dot["index"] for dot in dots if dot["current"] is not None
    ] == [15]
    assert dots[15]["current"] == "page"
    titles = [slide.title for slide in _long_deck().slides]
    for page_number, (dot, title) in enumerate(zip(dots, titles), start=1):
        assert str(page_number) in dot["label"]
        assert title in dot["label"]
    assert ellipses == [
        {"tag": "SPAN", "hidden": "true"},
        {"tag": "SPAN", "hidden": "true"},
    ]


def test_mobile_long_deck_navigation_keeps_visible_buttons_inside_window(
    tmp_path: Path,
):
    output = tmp_path / "long-deck.html"
    output.write_text(_render_long_deck(), encoding="utf-8")

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 390, "height": 844})
        page.goto(output.as_uri())
        page.wait_for_function(
            "() => document.querySelectorAll('.nav-dot').length === 31"
        )
        page.evaluate("window.kingdee.slides.show(15)")
        geometry = page.locator(".nav-dots").evaluate(
            """nav => {
              const bounds = nav.getBoundingClientRect();
              return [...nav.querySelectorAll('.nav-dot:not([hidden])')].map(
                (node) => {
                  const rect = node.getBoundingClientRect();
                  return {
                    index: Number(node.dataset.slideIndex),
                    inside:
                      rect.left >= bounds.left - 0.5 &&
                      rect.right <= bounds.right + 0.5,
                    hit:
                      document.elementFromPoint(
                        rect.left + rect.width / 2,
                        rect.top + rect.height / 2
                      ) === node,
                    tabIndex: node.tabIndex,
                  };
                }
              );
            }"""
        )
        browser.close()

    assert [item["index"] for item in geometry] == [0, 15, 30]
    assert all(item["inside"] for item in geometry)
    assert all(item["hit"] for item in geometry)
    assert all(item["tabIndex"] == 0 for item in geometry)


def test_browser_qa_rejects_a_long_deck_clipped_only_in_the_middle(
    tmp_path: Path,
):
    output = tmp_path / "long-deck-middle-clipped.html"
    regression = """
const originalShowForRegression = window.kingdee.slides.show.bind(
  window.kingdee.slides
);
window.kingdee.slides.show = function(index) {
  originalShowForRegression(index);
  if (this.index !== Math.floor(this.slides.length / 2)) return;
  const dots = [...this.navDots.querySelectorAll('.nav-dot')];
  this.navDots.querySelectorAll('.nav-ellipsis').forEach((node) => node.remove());
  const visible = new Set([0, dots.length - 1]);
  for (let position = this.index - 2; position <= this.index + 2; position += 1) {
    visible.add(position);
  }
  dots.forEach((dot, position) => {
    dot.hidden = !visible.has(position);
    dot.tabIndex = visible.has(position) ? 0 : -1;
  });
  const ordered = [...visible].sort((left, right) => left - right);
  ordered.slice(0, -1).forEach((position, orderedIndex) => {
    if (ordered[orderedIndex + 1] - position <= 1) return;
    const ellipsis = document.createElement('span');
    ellipsis.className = 'nav-ellipsis';
    ellipsis.setAttribute('aria-hidden', 'true');
    ellipsis.textContent = '…';
    dots[position].after(ellipsis);
  });
};
"""
    output.write_text(
        _render_long_deck().replace("</script>", regression + "</script>", 1),
        encoding="utf-8",
    )

    result = run_browser_qa(
        output,
        viewports=[(390, 844)],
        work_dir=tmp_path / "browser",
    )

    assert not result.ok
    assert "runtime_controls_discoverable" in result.report.codes


def test_issue_details_are_additive_and_preserve_legacy_positional_arguments():
    legacy = Issue("legacy_code", "legacy message", "warning", "slide-09")

    assert legacy.code == "legacy_code"
    assert legacy.message == "legacy message"
    assert legacy.severity == "warning"
    assert legacy.slide_id == "slide-09"
    assert legacy.details == {}

    structured = Issue(
        "runtime_control_overlap",
        "navigation overlaps footer",
        slide_id="slide-09",
        details={
            "viewport": "1280x720",
            "selectors": [".nav-dots", ".page-footer"],
            "overlap": {"width": 120, "height": 18},
        },
    )
    payload = ValidationReport((structured,)).to_dict()["issues"][0]

    assert payload["details"] == structured.details


def test_geometry_retry_accepts_content_overlap_but_not_runtime_control_overlap():
    content_report = ValidationReport(
        (
            Issue(
                "content_element_overlap",
                "two content regions overlap",
                slide_id="slide-18",
            ),
        )
    )
    runtime_report = ValidationReport(
        (
            Issue(
                "runtime_control_overlap",
                "navigation overlaps footer",
                slide_id="slide-18",
            ),
        )
    )

    assert "element_overlap" not in GEOMETRY_RETRY_CODES
    assert _geometry_retry_targets(content_report) == {
        "slide-18": {"content_element_overlap"}
    }
    assert _geometry_retry_targets(runtime_report) is None


def test_four_long_info_cards_emit_a_deterministic_two_by_two_marker():
    cards = Component(
        kind="info-cards",
        data={
            "items": [
                {
                    "title": f"能力 {index}",
                    "text": "统一权限、数据与业务上下文，让智能体在受控边界内完成连续任务。",
                }
                for index in range(1, 5)
            ]
        },
    )

    rendered = render_component(cards, lambda _: "", lambda *_: ("", ""), "light")
    grid = BeautifulSoup(rendered, "html.parser").select_one(".card-grid")

    assert len(grid.select(".info-card")) == 4
    assert grid["data-card-count"] == "4"
    assert grid["data-card-layout"] == "2x2"
