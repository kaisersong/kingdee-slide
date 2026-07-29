"""Task 7 RED/GREEN tests for kingdee_slide.editor.parser.parse_structured_html."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from kingdee_slide.editor.parser import parse_structured_html
from kingdee_slide.errors import ContractError
from kingdee_slide.renderer.html import render_deck
from kingdee_slide.scenarios.standard import STANDARD_SCENARIO
from kingdee_slide.scenarios.standard.normalize import normalize_standard
from kingdee_slide.scenarios.standard.plan import plan_standard
from kingdee_slide.validation.ir import validate_deck_or_raise


ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "tests" / "fixtures" / "standard-identity-v1.yaml"


def _structured_html() -> str:
    raw = yaml.safe_load(FIXTURE.read_text(encoding="utf-8"))
    model = normalize_standard(raw)
    validated = validate_deck_or_raise(
        plan_standard(model), scenario=STANDARD_SCENARIO, model=model
    )
    return render_deck(validated, editor_mode="structured", runtime_version="1.0.0")


def test_parses_a_genuine_structured_artifact_into_doc_and_snapshot():
    html_text = _structured_html()
    parsed = parse_structured_html(html_text)
    assert parsed["document"]["format"] == "kingdee-slide"
    assert parsed["document"]["schemaVersion"] == 1
    assert parsed["snapshot"]["contractVersion"] == 1
    assert parsed["artifactHash"].startswith("sha256:")
    assert len(parsed["artifactHash"]) == 71


def test_artifact_hash_changes_when_a_single_byte_changes():
    html_text = _structured_html()
    first = parse_structured_html(html_text)["artifactHash"]
    tampered = html_text.replace(
        "<!doctype html>", "<!doctype html>", 1
    ) + "\n<!-- extra byte -->"
    second = parse_structured_html(tampered)["artifactHash"]
    assert first != second


def test_rejects_html_with_no_embedded_editor_doc():
    with pytest.raises(ContractError):
        parse_structured_html("<html><body>no doc here</body></html>")


def test_rejects_duplicate_dom_ids():
    html_text = _structured_html()
    # Duplicate the id of the first slide section onto a second, harmless
    # node -- a naive parser that only checks known contract fields could
    # miss this, but the shared envelope check must not.
    first_slide_id_start = html_text.index("<section")
    id_start = html_text.index('id="', first_slide_id_start)
    id_end = html_text.index('"', id_start + 4)
    slide_id = html_text[id_start + 4 : id_end]
    tampered = html_text.replace(
        "</body>",
        f'<div id="{slide_id}"></div></body>',
        1,
    )
    with pytest.raises(ContractError):
        parse_structured_html(tampered)


def test_rejects_locked_notes_tampered_directly_in_dom():
    html_text = _structured_html()
    # Flip a locked node's text without touching the embedded EditorDoc:
    # this must be caught by DOM/doc reconciliation, not silently
    # accepted into a "controlled clone".
    marker = 'id="kd-locked:'
    start = html_text.index(marker)
    tag_end = html_text.index(">", start) + 1
    close_tag_start = html_text.index("<", tag_end)
    tampered = (
        html_text[:tag_end]
        + "TAMPERED LOCKED TEXT"
        + html_text[close_tag_start:]
    )
    with pytest.raises(ContractError):
        parse_structured_html(tampered)


def test_rejects_hidden_template_with_duplicate_binding_path():
    html_text = _structured_html()
    # A <template> element is inert in a real browser (its content is
    # never part of the live DOM a browser-side extractSnapshot() sees),
    # but a naive HTML-text parser might still walk into it. Smuggling a
    # second binding for an existing path there must not be accepted.
    injected = (
        '<template><h2 data-kd-binding="sys.cover.title" '
        'data-kd-policy="cover-title">HIDDEN DUPLICATE</h2></template>'
    )
    tampered = html_text.replace("</body>", injected + "</body>", 1)
    with pytest.raises(ContractError):
        parse_structured_html(tampered)


def test_rejects_foreign_namespace_element_with_spoofed_binding_attribute():
    html_text = _structured_html()
    injected = (
        '<svg><rect data-kd-binding="sys.cover.title" '
        'data-kd-policy="cover-title" width="1" height="1"></rect></svg>'
    )
    tampered = html_text.replace("</body>", injected + "</body>", 1)
    with pytest.raises(ContractError):
        parse_structured_html(tampered)
