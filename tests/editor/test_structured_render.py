from __future__ import annotations

import json
import importlib.util
import hashlib
from dataclasses import replace
from functools import lru_cache
from pathlib import Path
import unicodedata

import pytest
import yaml
from bs4 import BeautifulSoup

from kingdee_slide.editor.hashes import document_hash, serialize_editor_doc_script_data
from kingdee_slide.ir import Component
from kingdee_slide.pipeline import generate_file
from kingdee_slide.renderer.html import render_deck
from kingdee_slide.scenarios.meeting_report import (
    MEETING_REPORT_SCENARIO,
    normalize_meeting,
    plan_meeting,
)
from kingdee_slide.scenarios.standard import STANDARD_SCENARIO
from kingdee_slide.scenarios.standard.normalize import normalize_standard
from kingdee_slide.scenarios.standard.plan import plan_standard
from kingdee_slide.validation.html import validate_html_text
from kingdee_slide.validation.ir import validate_deck_or_raise
from kingdee_slide.validation.issues import ValidationReport
from kingdee_slide.validation.structure import html_structure, structure_sha256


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


def _validated_meeting():
    raw = json.loads(
        (ROOT / "tests/fixtures/meeting-identity-v1.json").read_text(
            encoding="utf-8"
        )
    )
    model = normalize_meeting(raw)
    return validate_deck_or_raise(
        plan_meeting(model),
        scenario=MEETING_REPORT_SCENARIO,
        model=model,
    )


@lru_cache(maxsize=1)
def _structured_html() -> str:
    return render_deck(
        _validated_standard(),
        editor_mode="structured",
        runtime_version="1.0.0",
    )


def test_structured_html_embeds_one_safe_verified_read_only_editor_doc():
    validated = _validated_standard()
    html_text = _structured_html()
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
    html_text = _structured_html()
    soup = BeautifulSoup(html_text, "html.parser")

    assert soup.select("[data-kd-binding][data-kd-policy]")
    component_ids = {
        str(component["data-component-id"])
        for component in soup.select("[data-component-id]")
    }
    assert "component-metrics" in component_ids
    assert soup.select('[id^="kd-locked:"]')
    closing = soup.select_one('section.slide[data-role="closing"]')
    assert closing is not None
    assert closing["role"] == "img"
    assert closing["aria-label"] == "致谢页"


def test_structured_render_preserves_business_whitespace_and_unicode():
    base = _validated_standard()
    slides = list(base.deck.slides)
    slide_index = next(
        index for index, slide in enumerate(slides) if slide.id == "slide-metrics"
    )
    slide = slides[slide_index]
    components = list(slide.components)
    component = components[0]
    data = json.loads(json.dumps(component.data, ensure_ascii=False))
    padded_label = "  PADDED\r\nCafe\u0301  "
    data["items"][0]["label"] = padded_label
    components[0] = Component(
        id=component.id,
        kind=component.kind,
        data=data,
        source_refs=component.source_refs,
    )
    slides[slide_index] = replace(
        slide,
        title="  TITLE Cafe\u0301  ",
        subtitle="  SUBTITLE\r\nCafe\u0301  ",
        components=tuple(components),
    )
    validated = validate_deck_or_raise(
        replace(base.deck, slides=tuple(slides)),
        scenario=STANDARD_SCENARIO,
        model=None,
    )

    html_text = render_deck(
        validated,
        editor_mode="structured",
        runtime_version="1.0.0",
    )
    soup = BeautifulSoup(html_text, "html.parser")
    doc_script = soup.select_one("script#kingdee-doc")
    assert doc_script is not None
    doc = json.loads(doc_script.string or doc_script.get_text())

    assert not validate_html_text(html_text, validated.deck).fatal
    assert doc["slides"][3]["title"]["value"] == unicodedata.normalize(
        "NFC", "  TITLE Cafe\u0301  "
    )
    assert doc["slides"][3]["subtitle"]["value"] == unicodedata.normalize(
        "NFC", "  SUBTITLE\r\nCafe\u0301  "
    ).replace("\r\n", "\n")
    label = soup.select_one(
        '[data-kd-binding="component-metrics.items.metric-01.label"]'
    )
    assert label is not None
    assert unicodedata.normalize("NFC", label.get_text()).replace(
        "\r\n", "\n"
    ) == unicodedata.normalize("NFC", padded_label).replace("\r\n", "\n")


def test_meeting_structured_render_reconciles_actual_legacy_type_roles():
    validated = _validated_meeting()

    html_text = render_deck(
        validated,
        editor_mode="structured",
        runtime_version="1.0.0",
    )

    assert not validate_html_text(html_text, validated.deck).fatal


def test_structured_render_accepts_non_visual_statement_emphasis_bool():
    base = _validated_standard()
    slides = list(base.deck.slides)
    slide_index = next(
        index for index, slide in enumerate(slides) if slide.id == "slide-actions"
    )
    slide = slides[slide_index]
    components = list(slide.components)
    component = components[0]
    components[0] = Component(
        id=component.id,
        kind=component.kind,
        data={**component.data, "emphasis": True},
        source_refs=component.source_refs,
    )
    slides[slide_index] = replace(slide, components=tuple(components))
    validated = validate_deck_or_raise(
        replace(base.deck, slides=tuple(slides)),
        scenario=STANDARD_SCENARIO,
        model=None,
    )

    html_text = render_deck(
        validated,
        editor_mode="structured",
        runtime_version="1.0.0",
    )

    assert not validate_html_text(html_text, validated.deck).fatal


def test_legacy_renderer_default_does_not_embed_editor_contract():
    html_text = render_deck(_validated_standard())

    assert 'data-kingdee-artifact="legacy"' in html_text
    assert "kingdee-doc" not in html_text
    assert "data-document-sha256" not in html_text
    assert "class SlidePresentation" in html_text
    assert "function saveFile" in html_text


@pytest.mark.parametrize(
    ("factory", "expected_sha256"),
    [
        (
            _validated_standard,
            "08694768011046f1b93d2507acf6ba6586124d48a2414fd76ffb70161c302829",
        ),
        (
            _validated_meeting,
            "9e4be518073d3d2805a084d9dc51e1ee63cff8c22b438be383c74fbd845b9a7d",
        ),
    ],
)
def test_legacy_identity_fixture_bytes_remain_pinned(factory, expected_sha256):
    html_text = render_deck(factory())

    assert hashlib.sha256(html_text.encode("utf-8")).hexdigest() == expected_sha256


@pytest.mark.parametrize(
    "tamper",
    [
        lambda soup: soup.select_one("[data-kd-binding]").__setitem__(
            "data-kd-binding", "tampered.binding"
        ),
        lambda soup: soup.select_one("section.slide").__setitem__(
            "data-notes", "tampered"
        ),
        lambda soup: soup.select_one("section.slide").__setitem__(
            "data-layout", "tampered"
        ),
        lambda soup: soup.select_one("[data-component-id]").__setitem__(
            "data-component-id", "tampered-component"
        ),
        lambda soup: setattr(
            soup.select_one("section.slide h1"),
            "string",
            "visible-title-tampered",
        ),
        lambda soup: soup.select_one("section.slide").__setitem__(
            "data-surface", "light"
        ),
        lambda soup: soup.select_one("[data-kd-binding]").__setitem__(
            "data-type-role", "heading"
        ),
        lambda soup: soup.select_one("[data-kd-binding]").__setitem__(
            "data-cover-field", "speaker"
        ),
        lambda soup: soup.select_one("[data-kd-binding]").__setitem__(
            "role", "presentation"
        ),
        lambda soup: soup.select_one("[data-kd-binding]").__setitem__(
            "aria-label", "tampered"
        ),
    ],
)
def test_structured_validator_rejects_dom_tamper_even_with_valid_embedded_doc(tamper):
    html_text = _structured_html()
    soup = BeautifulSoup(html_text, "html.parser")
    tamper(soup)

    report = validate_html_text(str(soup))

    assert "structured_contract_invalid" in report.codes
    assert not report.ok


@pytest.mark.parametrize(
    "tamper",
    [
        lambda soup: setattr(
            soup.select_one(".cover-confidentiality"),
            "string",
            "tampered-locked-classification",
        ),
        lambda soup: setattr(
            soup.select_one(".agenda-index"),
            "string",
            "99",
        ),
        lambda soup: soup.select_one(".agenda-index").__setitem__(
            "data-kd-derived-from",
            "tampered.source",
        ),
        lambda soup: soup.select_one(".cover-confidentiality").__setitem__(
            "data-cover-field",
            "speaker",
        ),
        lambda soup: soup.select_one("main").__setitem__(
            "aria-label",
            "tampered-unregistered-allowlist-attribute",
        ),
        lambda soup: soup.select_one(
            'section.slide[data-role="closing"]'
        ).__setitem__("aria-label", "tampered-closing-label"),
        lambda soup: soup.select_one(
            "[data-type-role='footer']:not([data-kd-binding])"
        ).__setitem__("data-type-role", "body"),
    ],
)
def test_structured_validator_rejects_locked_derived_and_unregistered_attr_tamper(
    tamper,
):
    soup = BeautifulSoup(_structured_html(), "html.parser")
    tamper(soup)

    report = validate_html_text(str(soup))

    assert "structured_contract_invalid" in report.codes
    assert not report.ok


def test_structured_validator_rejects_visible_binding_business_order_tamper():
    soup = BeautifulSoup(_structured_html(), "html.parser")
    metrics = soup.select_one('[data-component-id="component-metrics"]')
    assert metrics is not None
    first_item = metrics.select_one(".metric")
    assert first_item is not None
    first_item.extract()
    metrics.append(first_item)

    report = validate_html_text(str(soup), _validated_standard().deck)

    assert "structured_contract_invalid" in report.codes
    assert not report.ok


@pytest.mark.parametrize(
    ("attribute", "value"),
    [
        ("data-kingdee-artifact-version", "2"),
        ("data-runtime-version", "9.9.9"),
        ("data-policy-version", "2"),
        ("data-brand-contract", "forged-brand"),
        ("data-scenario", "meeting-report"),
        ("data-deck-id", "forged-deck"),
        ("data-editor-state", "integrity-error"),
        ("data-source-trace-status", "unverified"),
    ],
)
def test_structured_validator_rejects_body_authority_tamper(attribute, value):
    soup = BeautifulSoup(_structured_html(), "html.parser")
    soup.body[attribute] = value

    report = validate_html_text(str(soup))

    assert "structured_contract_invalid" in report.codes
    assert not report.ok


def test_structured_validator_rejects_legacy_downgrade_with_contract_residue():
    soup = BeautifulSoup(_structured_html(), "html.parser")
    soup.body["data-kingdee-artifact"] = "legacy"
    soup.select_one("section.slide h1").string = "downgraded-visible-tamper"
    marker = soup.new_tag("script")
    marker.string = (
        "class SlidePresentation {}; class PresentMode {}; "
        "function saveFile() {}"
    )
    soup.body.append(marker)

    report = validate_html_text(str(soup))

    assert "structured_contract_invalid" in report.codes
    assert not report.ok


def test_structured_validator_rejects_legacy_downgrade_with_partial_residue():
    soup = BeautifulSoup(_structured_html(), "html.parser")
    soup.body["data-kingdee-artifact"] = "legacy"
    soup.select_one("section.slide h1").string = "downgraded-visible-tamper"
    soup.select_one("script#kingdee-doc").decompose()
    for node in soup.select(
        "[data-kd-static-root], [data-kd-fallback-root], [data-kd-editor-root]"
    ):
        for attribute in (
            "data-kd-static-root",
            "data-kd-fallback-root",
            "data-kd-editor-root",
        ):
            node.attrs.pop(attribute, None)
    for node in soup.select("[data-kd-binding], [data-kd-policy]"):
        node.attrs.pop("data-kd-binding", None)
        node.attrs.pop("data-kd-policy", None)
    for attribute in (
        "data-document-sha256",
        "data-static-snapshot-sha256",
        "data-integrity-sha256",
        "data-runtime-version",
    ):
        soup.body.attrs.pop(attribute, None)
    marker = soup.new_tag("script")
    marker.string = (
        "class SlidePresentation {}; class PresentMode {}; "
        "function saveFile() {}"
    )
    soup.body.append(marker)
    soup.body["data-structure-sha256"] = structure_sha256(
        html_structure(soup.select("section.slide"))
    )

    report = validate_html_text(str(soup), _validated_standard().deck)

    assert soup.select('[id^="kd-locked:"]')
    assert soup.select("[data-component-id]")
    assert "structured_contract_invalid" in report.codes
    assert not report.ok


def test_structured_validator_converts_deep_binding_json_to_stable_failure():
    soup = BeautifulSoup(_structured_html(), "html.parser")
    binding = soup.select_one("[data-kd-binding]")
    binding["data-kd-binding"] = "component-forged.items.item.value"
    binding["data-kd-policy"] = "bar-chart-data-v1"
    binding.string = ("[" * 1200) + "0" + ("]" * 1200)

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
