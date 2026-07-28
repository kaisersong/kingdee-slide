"""Task 11B/11C RED/GREEN tests: bar-chart/donut-chart Phase 1A admission.

Resolves the display-vs-value DOM binding-claim ambiguity (bindings
attach to visible DOM nodes by exact text match, not field name) by
always materializing a `.display` binding -- computed from
f"{value:g}{unit}" when no explicit override exists, exactly mirroring
kingdee_slide.renderer.components' own formula -- rather than trying to
make the raw numeric `.value` binding itself browser-editable. The raw
`value` field (and therefore bar-ratio/conic-gradient geometry) is
never touched by a Phase 1A edit.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from kingdee_slide.editor.bindings import bindings_for_doc, phase1a_bindings_for_doc
from kingdee_slide.editor.compiler import compile_editor_doc
from kingdee_slide.editor.hashes import document_hash
from kingdee_slide.editor.parser import parse_structured_html
from kingdee_slide.editor.patch import apply_patch_operations
from kingdee_slide.editor.policy import resolve_editor_policy
from kingdee_slide.errors import ContractError
from kingdee_slide.renderer.html import render_structured_html_for_doc
from kingdee_slide.scenarios.standard import STANDARD_SCENARIO
from kingdee_slide.scenarios.standard.normalize import normalize_standard
from kingdee_slide.scenarios.standard.plan import plan_standard
from kingdee_slide.validation.ir import validate_deck_or_raise


ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "tests" / "fixtures" / "standard-identity-v1.yaml"


def _doc_with_bar_chart(items):
    raw = yaml.safe_load(FIXTURE.read_text(encoding="utf-8"))
    for section in raw["sections"]:
        for slide in section.get("slides", []):
            for comp in slide.get("components", []):
                if comp.get("kind") == "metrics":
                    comp["kind"] = "bar-chart"
                    comp["data"] = {"unit": "%", "items": items}
    model = normalize_standard(raw)
    validated = validate_deck_or_raise(
        plan_standard(model), scenario=STANDARD_SCENARIO, model=model
    )
    return compile_editor_doc(validated, runtime_version="1.0.0")


def _bar_chart_component(doc):
    for slide in doc["slides"]:
        for component in slide["components"]:
            if component["type"] == "bar-chart":
                return component
    raise AssertionError("doc has no bar-chart component")


def test_computed_default_display_binding_is_materialized_when_absent():
    doc = _doc_with_bar_chart(
        [
            {"id": "bar-01", "label": "A项", "value": 42},
            {"id": "bar-02", "label": "B项", "value": 10},
        ]
    )
    component = _bar_chart_component(doc)
    bindings = {b["path"]: b["value"] for b in bindings_for_doc(doc)}
    display_path = f"{component['binding']}.items.bar-01.display"
    assert bindings[display_path] == "42%"
    # The raw numeric value binding is untouched and still separately
    # present (used for chart geometry), unaffected by the synthesized
    # display binding.
    assert bindings[f"{component['binding']}.items.bar-01.value"] == 42


def test_explicit_display_override_is_not_duplicated_or_overwritten():
    doc = _doc_with_bar_chart(
        [
            {"id": "bar-01", "label": "A项", "value": 88, "display": "88 个"},
            {"id": "bar-02", "label": "B项", "value": 10},
        ]
    )
    component = _bar_chart_component(doc)
    bindings = [b for b in bindings_for_doc(doc) if b["path"].endswith(".display")]
    matching = [
        b for b in bindings
        if b["path"] == f"{component['binding']}.items.bar-01.display"
    ]
    assert len(matching) == 1
    assert matching[0]["value"] == "88 个"


def test_bar_chart_display_binding_matches_visible_dom_text():
    doc = _doc_with_bar_chart(
        [
            {"id": "bar-01", "label": "A项", "value": 42},
            {"id": "bar-02", "label": "B项", "value": 88, "display": "88 个"},
        ]
    )
    html_text = render_structured_html_for_doc(doc)
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html_text, "html.parser")
    component = _bar_chart_component(doc)
    node_01 = soup.select_one(
        f'[data-kd-binding="{component["binding"]}.items.bar-01.display"]'
    )
    assert node_01 is not None
    assert node_01.get_text() == "42%"
    node_02 = soup.select_one(
        f'[data-kd-binding="{component["binding"]}.items.bar-02.display"]'
    )
    assert node_02 is not None
    assert node_02.get_text() == "88 个"


def test_display_binding_is_phase1a_editable_but_value_is_not():
    doc = _doc_with_bar_chart(
        [
            {"id": "bar-01", "label": "A项", "value": 42},
            {"id": "bar-02", "label": "B项", "value": 10},
        ]
    )
    component = _bar_chart_component(doc)
    policy = resolve_editor_policy(doc)
    eligible = set(phase1a_bindings_for_doc(doc, policy))
    assert f"{component['binding']}.items.bar-01.display" in eligible
    assert f"{component['binding']}.items.bar-01.label" in eligible
    assert f"{component['binding']}.items.bar-01.value" not in eligible


def test_patching_display_does_not_touch_underlying_numeric_value():
    doc = _doc_with_bar_chart(
        [
            {"id": "bar-01", "label": "A项", "value": 42},
            {"id": "bar-02", "label": "B项", "value": 10},
        ]
    )
    component = _bar_chart_component(doc)
    binding = f"{component['binding']}.items.bar-01.display"

    updated = apply_patch_operations(
        doc,
        [{"op": "replace", "binding": binding, "value": "四十二个百分点"}],
        expected_document_hash=document_hash(doc),
    )
    updated_component = _bar_chart_component(updated)
    item = next(
        item for item in updated_component["data"]["items"] if item["id"] == "bar-01"
    )
    assert item["value"] == 42
    assert item["display"] == "四十二个百分点"

    html_text = render_structured_html_for_doc(updated)
    assert "四十二个百分点" in html_text
    # Ratio/geometry-affecting numeric value is untouched by the caption
    # edit; re-parsing must still reconcile cleanly.
    reparsed = parse_structured_html(html_text)
    assert reparsed["document"]["documentHash"] == updated["documentHash"]


def test_patch_rejects_direct_write_to_raw_numeric_value_binding():
    doc = _doc_with_bar_chart(
        [
            {"id": "bar-01", "label": "A项", "value": 42},
            {"id": "bar-02", "label": "B项", "value": 10},
        ]
    )
    component = _bar_chart_component(doc)
    with pytest.raises(ContractError):
        apply_patch_operations(
            doc,
            [
                {
                    "op": "replace",
                    "binding": f"{component['binding']}.items.bar-01.value",
                    "value": 999,
                }
            ],
            expected_document_hash=document_hash(doc),
        )


def test_donut_chart_gets_the_same_computed_display_binding():
    raw = yaml.safe_load(FIXTURE.read_text(encoding="utf-8"))
    for section in raw["sections"]:
        for slide in section.get("slides", []):
            for comp in slide.get("components", []):
                if comp.get("kind") == "metrics":
                    comp["kind"] = "donut-chart"
                    comp["data"] = {
                        "unit": "%",
                        "items": [
                            {"id": "donut-01", "label": "A项", "value": 42},
                            {"id": "donut-02", "label": "B项", "value": 58},
                        ],
                    }
    model = normalize_standard(raw)
    validated = validate_deck_or_raise(
        plan_standard(model), scenario=STANDARD_SCENARIO, model=model
    )
    doc = compile_editor_doc(validated, runtime_version="1.0.0")
    component = next(
        component
        for slide in doc["slides"]
        for component in slide["components"]
        if component["type"] == "donut-chart"
    )
    policy = resolve_editor_policy(doc)
    eligible = set(phase1a_bindings_for_doc(doc, policy))
    assert f"{component['binding']}.items.donut-01.display" in eligible
    assert f"{component['binding']}.items.donut-01.value" not in eligible
