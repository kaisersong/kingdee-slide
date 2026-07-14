from kingdee_slide.ir import KingdeeDeck, Slide
from kingdee_slide.renderer.html import render_deck
from kingdee_slide.scenarios.standard import STANDARD_SCENARIO
from kingdee_slide.validation.html import validate_html_text
from kingdee_slide.validation.ir import validate_deck_or_raise


def rendered_minimum_html():
    deck = KingdeeDeck(
        deck_id="html-demo",
        scenario="standard",
        metadata={"title": "年度汇报"},
        slides=(
            Slide(id="slide-01", role="cover", title="年度汇报"),
            Slide(id="slide-02", role="closing", title="谢谢"),
        ),
    )
    return render_deck(validate_deck_or_raise(deck, scenario=STANDARD_SCENARIO))


def test_generated_html_passes_static_validation():
    assert validate_html_text(rendered_minimum_html()).ok


def test_html_rejects_external_dependencies():
    report = validate_html_text(
        '<!doctype html><html><body><script src="https://example.com/a.js"></script></body></html>'
    )
    assert "external_dependency" in report.codes


def test_html_rejects_external_executable_and_local_image_sources():
    for src in ("https://example.com/a.png", "javascript:alert(1)", "file:///tmp/a.png"):
        report = validate_html_text(f'<!doctype html><html><body><img src="{src}"></body></html>')
        assert "unsafe_image_source" in report.codes


def test_html_rejects_unresolved_values_and_absolute_user_paths():
    html = '<!doctype html><html><body><p>undefined</p><p>/Users/demo/project/file.png</p></body></html>'
    report = validate_html_text(html)
    assert "unresolved_value" in report.codes
    assert "absolute_local_path" in report.codes


def test_html_rejects_slide_count_or_id_mismatch():
    deck = KingdeeDeck(
        deck_id="expected",
        scenario="standard",
        metadata={"title": "汇报"},
        slides=(
            Slide(id="slide-01", role="cover", title="汇报"),
            Slide(id="slide-02", role="closing", title="谢谢"),
        ),
    )
    report = validate_html_text(
        '<!doctype html><html><body><section class="slide" id="wrong"></section></body></html>',
        expected_deck=deck,
    )
    assert "slide_count_mismatch" in report.codes
    assert "slide_id_mismatch" in report.codes
