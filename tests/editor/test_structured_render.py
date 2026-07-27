from __future__ import annotations

import json
from pathlib import Path

import yaml
from bs4 import BeautifulSoup

from kingdee_slide.editor.hashes import document_hash, serialize_editor_doc_script_data
from kingdee_slide.renderer.html import render_deck
from kingdee_slide.scenarios.standard import STANDARD_SCENARIO
from kingdee_slide.scenarios.standard.normalize import normalize_standard
from kingdee_slide.scenarios.standard.plan import plan_standard
from kingdee_slide.validation.html import validate_html_text
from kingdee_slide.validation.ir import validate_deck_or_raise


ROOT = Path(__file__).resolve().parents[2]


def _validated_standard():
    raw = yaml.safe_load(
        (ROOT / "tests/fixtures/standard-identity-v1.yaml").read_text(encoding="utf-8")
    )
    model = normalize_standard(raw)
    return validate_deck_or_raise(
        plan_standard(model),
        scenario=STANDARD_SCENARIO,
        model=model,
    )


def test_structured_html_embeds_one_safe_verified_read_only_editor_doc():
    validated = _validated_standard()
    html_text = render_deck(
        validated,
        editor_mode="structured",
        runtime_version="1.0.0",
    )
    soup = BeautifulSoup(html_text, "html.parser")
    scripts = soup.select('script#kingdee-doc[type="application/json"]')

    assert len(scripts) == 1
    doc = json.loads(scripts[0].string or scripts[0].get_text())
    assert serialize_editor_doc_script_data(doc) in html_text
    assert document_hash(doc) == doc["documentHash"]
    assert soup.body["data-kingdee-artifact"] == "structured"
    assert soup.body["data-editor-state"] == "verified"
    assert soup.body["data-document-sha256"] == doc["documentHash"]
    assert soup.body["data-static-snapshot-sha256"] == doc["staticSnapshotHash"]
    assert soup.body["data-integrity-sha256"] == doc["integrityHash"]
    assert not soup.select("[contenteditable]")
    assert not soup.select('[data-action="edit"], [data-action="save"]')
    assert "function saveFile" not in html_text
    assert not validate_html_text(html_text, validated.deck).fatal


def test_structured_visible_dom_has_contract_bindings_and_components():
    html_text = render_deck(
        _validated_standard(),
        editor_mode="structured",
        runtime_version="1.0.0",
    )
    soup = BeautifulSoup(html_text, "html.parser")

    assert soup.select("[data-kd-binding][data-kd-policy]")
    component_ids = {
        str(component["data-component-id"])
        for component in soup.select("[data-component-id]")
    }
    assert "component-metrics" in component_ids
    assert soup.select("[data-kd-locked]")


def test_legacy_renderer_default_does_not_embed_editor_contract():
    html_text = render_deck(_validated_standard())

    assert 'data-kingdee-artifact="legacy"' in html_text
    assert "kingdee-doc" not in html_text
    assert "data-document-sha256" not in html_text
    assert "class SlidePresentation" in html_text
    assert "function saveFile" in html_text

