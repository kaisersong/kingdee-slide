import pytest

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


def test_html_allows_only_canonical_sidecar_media_urls():
    digest = "a" * 64
    root = "./deck.assets/b-123456789abc"
    html = f'''<!doctype html><html><body
      data-media-manifest="{root}/media-manifest.json">
      <img src="{root}/images/{digest}.png">
      <video src="{root}/videos/{digest}.mp4"
        poster="{root}/posters/{digest}.jpg">
        <track src="data:text/vtt;base64,V0VCVlRUCgowMDowMC4wMDAgLS0+IDAwOjAxLjAwMApDYXB0aW9uCg==">
      </video>
    </body></html>'''

    assert validate_html_text(html).ok


@pytest.mark.parametrize(
    "html",
    [
        '<!doctype html><html><head><base href="https://example.com/"></head></html>',
        '<!doctype html><html><body><meta http-equiv="refresh" content="0;https://example.com"></body></html>',
        '<!doctype html><html><body><img srcset="./deck.assets/a.png 1x, https://example.com/a.png 2x"></body></html>',
        '<!doctype html><html><body><picture><source srcset="data:image/png;base64,AA== 1x, https://example.com/a.png 2x"></picture></body></html>',
        '<!doctype html><html><body><video src="./deck.assets/../private.mp4"></video></body></html>',
        '<!doctype html><html><body><img src="./other.assets/b-123456789abc/images/a.png"></body></html>',
    ],
)
def test_html_rejects_noncanonical_media_loading_paths(html: str):
    report = validate_html_text(html)
    assert {"external_dependency", "unsafe_image_source", "unsafe_media_source"}.intersection(
        report.codes
    )


def test_html_rejects_malformed_inline_image_and_poster_data_urls():
    html = '''<!doctype html><html><body>
      <img src="data:image/png;base64,AA==">
      <video poster="data:image/svg+xml;base64,AA=="></video>
    </body></html>'''

    report = validate_html_text(html)

    assert "unsafe_image_source" in report.codes
    assert "unsafe_media_source" in report.codes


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
