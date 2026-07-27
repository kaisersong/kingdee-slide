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


def test_runtime_uses_slide_creator_shared_shell():
    soup = BeautifulSoup(rendered_html(), "html.parser")

    assert not soup.select_one(".controls")
    assert soup.select_one(".nav-dots[data-nav-dots]")
    assert soup.select_one("#present-btn[data-action='present']")
    assert soup.select_one("#present-exit[data-action='present-exit']")
    assert not soup.select_one(".edit-hotzone")
    assert soup.select_one(".edit-toggle[data-action='edit']")
    assert soup.select_one(".edit-save[data-action='save']")


def test_shared_shell_is_low_chrome_and_touch_accessible():
    css = BeautifulSoup(rendered_html(), "html.parser").style.get_text()

    assert ".deck-viewport { position: fixed; inset: 0; overflow: hidden; touch-action: none;" in css
    assert ".nav-dots" in css
    assert ".nav-dot::before" in css
    assert "body:hover #present-btn" in css
    assert ".edit-toggle, .edit-save { display: grid; width: 34px; height: 34px;" in css
    assert ".edit-save { display: none; }" in css
    assert "body.editing .edit-save { display: grid; }" in css
    assert "@media (pointer: coarse)" in css
    assert 'body[data-export-progress="false"] .nav-dots' in css
    assert 'body[data-export-progress="false"] #present-btn' in css
    assert ".controls" not in css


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

    assert {"Present", "Exit presentation", "编辑", "保存 HTML"}.issubset(labels)
    assert "Previous slide" not in labels
    assert "Next slide" not in labels
    assert not soup.select('[data-action="export"]')
    assert soup.select_one('[data-counter][aria-live="polite"]')
    present_counter = soup.select_one('[data-present-counter]')
    assert present_counter.get("aria-hidden") == "true"
    assert not present_counter.has_attr("aria-live")


def test_edit_button_is_directly_visible_icon_only_and_save_starts_hidden():
    soup = BeautifulSoup(rendered_html(), "html.parser")
    edit = soup.select_one('[data-action="edit"]')
    save = soup.select_one('[data-action="save"]')

    assert edit.get_text(strip=True) == "✎"
    assert edit["title"] == "编辑"
    assert save.get_text(strip=True) == "↓"
    assert save["title"] == "保存 HTML"
    script = soup.script.get_text()
    assert "toggle.textContent = editing ? '✓' : '✎';" in script
    assert "data-edit-hotzone" not in script


def test_runtime_updates_shared_shell_and_supports_touch_exit():
    script = BeautifulSoup(rendered_html(), "html.parser").script.get_text()

    for marker in (
        "setupNavDots",
        "aria-current",
        "data-slide-index",
        "present-controls-visible",
        "2000",
        "event.key.toLowerCase() === 'e' && !document.body.classList.contains('presenting')",
        "closest('.nav-dots')",
    ):
        assert marker in script


def test_every_slide_has_notes_and_stable_dimensions():
    soup = BeautifulSoup(rendered_html(), "html.parser")
    slides = soup.select("section.slide")

    assert all(slide.has_attr("data-notes") for slide in slides)
    css = soup.select_one("style").get_text()
    assert "width: 1280px" in css
    assert "height: 720px" in css


def test_legacy_save_is_one_way_degradation_and_removes_formal_deck_hash():
    script = BeautifulSoup(rendered_html(), "html.parser").script.get_text()

    assert "clonedBody.dataset.editorState = 'validation-required';" in script
    assert "clonedBody.dataset.sourceTraceStatus = 'unverified';" in script
    assert "clonedBody.removeAttribute('data-deck-sha256');" in script
    assert "data-source-trace-status', 'edited-unvalidated'" not in script


def test_generated_legacy_cover_uses_only_canonical_classification_binding():
    cover = BeautifulSoup(rendered_html(), "html.parser").select_one(
        '[data-role="cover"]'
    )

    assert len(cover.select('[data-cover-field="classification"]')) == 1
    assert not cover.select('[data-cover-field="confidentiality"]')
