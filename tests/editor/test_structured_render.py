from __future__ import annotations

import json
import importlib.util
from pathlib import Path

import pytest
import yaml
from bs4 import BeautifulSoup

from kingdee_slide.editor.hashes import document_hash, serialize_editor_doc_script_data
from kingdee_slide.pipeline import generate_file
from kingdee_slide.renderer.html import render_deck
from kingdee_slide.scenarios.standard import STANDARD_SCENARIO
from kingdee_slide.scenarios.standard.normalize import normalize_standard
from kingdee_slide.scenarios.standard.plan import plan_standard
from kingdee_slide.validation.html import validate_html_text
from kingdee_slide.validation.ir import validate_deck_or_raise
from kingdee_slide.validation.issues import ValidationReport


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


@pytest.mark.parametrize(
    "tamper",
    [
        lambda soup: soup.select_one(".kd-contract-binding").__setitem__(
            "data-kd-binding", "tampered.binding"
        ),
        lambda soup: setattr(
            soup.select_one(".kd-contract-locked"),
            "string",
            "tampered",
        ),
        lambda soup: soup.select_one("section.slide").__setitem__(
            "data-layout", "tampered"
        ),
        lambda soup: soup.select_one("[data-component-id]").__setitem__(
            "data-component-id", "tampered-component"
        ),
    ],
)
def test_structured_validator_rejects_dom_tamper_even_with_valid_embedded_doc(tamper):
    html_text = render_deck(
        _validated_standard(),
        editor_mode="structured",
        runtime_version="1.0.0",
    )
    soup = BeautifulSoup(html_text, "html.parser")
    tamper(soup)

    report = validate_html_text(str(soup))

    assert "structured_contract_invalid" in report.codes
    assert not report.ok


def test_structured_pipeline_is_explicit_relaxed_only(tmp_path):
    output = tmp_path / "deck.html"
    source = ROOT / "tests/fixtures/standard-identity-v1.yaml"

    result = generate_file(
        "standard",
        source,
        output,
        strict=False,
        editor_mode="structured",
        browser_runner=lambda _path: ValidationReport(),
    )
    blocked = generate_file(
        "standard",
        source,
        tmp_path / "blocked.html",
        strict=True,
        editor_mode="structured",
        browser_runner=lambda _path: ValidationReport(),
    )

    assert result.ok, result.report.to_dict()
    assert 'data-kingdee-artifact="structured"' in output.read_text(encoding="utf-8")
    assert not blocked.ok
    assert "structured_release_not_enabled" in blocked.report.codes


def test_generate_cli_requires_relaxed_pair_for_structured_mode():
    path = ROOT / "scripts/generate.py"
    spec = importlib.util.spec_from_file_location("structured_generate_cli", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    with pytest.raises(SystemExit) as exc:
        module.main(
            [
                "--scenario",
                "standard",
                "--input",
                "input.yaml",
                "--output",
                "output.html",
                "--editor-mode",
                "structured",
            ]
        )

    assert exc.value.code == 2
