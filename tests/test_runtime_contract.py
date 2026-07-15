import re

from bs4 import BeautifulSoup

from kingdee_slide.renderer.html import render_deck
from kingdee_slide.scenarios.standard import STANDARD_SCENARIO
from kingdee_slide.validation.ir import validate_deck_or_raise

from test_renderer import sample_deck


def rendered_html():
    return render_deck(
        validate_deck_or_raise(sample_deck(), scenario=STANDARD_SCENARIO)
    )


def test_runtime_supports_present_edit_save_notes_and_navigation():
    html = rendered_html()
    for marker in (
        "class SlidePresentation",
        "class PresentMode",
        "function saveFile",
        "contenteditable",
        "data-notes",
        "ArrowRight",
        "PageDown",
        "Escape",
        "F5",
        "addEventListener('wheel'",
        "touchstart",
        "touchmove",
        "touchend",
        "deltaMode",
        "isContentEditable",
    ):
        assert marker in html


def test_controls_are_discoverable_and_touch_surface_blocks_page_bounce():
    css = BeautifulSoup(rendered_html(), "html.parser").style.get_text()

    assert ".deck-viewport { position: fixed; inset: 0; overflow: hidden; touch-action: none;" in css
    assert "opacity: .42" in css
    assert "right: 14px" in css
    assert "flex-direction: column" in css
    assert "@media (orientation: portrait)" in css


def test_wheel_navigation_preserves_native_pinch_zoom():
    script = BeautifulSoup(rendered_html(), "html.parser").script.get_text()

    assert re.search(r"onWheel\(event\)\s*\{\s*if \(event\.ctrlKey\) return;", script)


def test_first_slide_is_visible_without_observer_callback():
    soup = BeautifulSoup(rendered_html(), "html.parser")
    first = soup.select_one("section.slide")

    assert "active" in first["class"]
    assert first["aria-hidden"] == "false"
    css = soup.select_one("style").get_text()
    slide_rule = re.search(r"\.slide\s*\{([^}]*)\}", css)
    assert slide_rule
    assert "opacity: 0" not in slide_rule.group(1)
    assert "visibility: hidden" in slide_rule.group(1)
    assert ".slide.active { visibility: visible" in css


def test_runtime_has_accessible_controls_but_no_export_button():
    soup = BeautifulSoup(rendered_html(), "html.parser")
    labels = {button.get("aria-label") for button in soup.select("button")}

    assert {"Previous slide", "Next slide", "Toggle edit mode", "Save HTML"}.issubset(labels)
    assert not soup.select('[data-action="export"]')
    assert soup.select_one('[aria-live="polite"]')


def test_every_slide_has_notes_and_stable_dimensions():
    soup = BeautifulSoup(rendered_html(), "html.parser")
    slides = soup.select("section.slide")

    assert all(slide.has_attr("data-notes") for slide in slides)
    css = soup.select_one("style").get_text()
    assert "width: 1280px" in css
    assert "height: 720px" in css
