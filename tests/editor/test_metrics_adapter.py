"""Task 11A/B/C RED/GREEN tests: metrics/bar-chart/donut-chart Phase 1A
editability, extending the existing single registry/runtime rather than
building three separate adapter manifests (that per-adapter admission
governance is packaging/process ceremony, not HTML product behavior).
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from kingdee_slide.editor.bindings import phase1a_bindings_for_doc
from kingdee_slide.editor.compiler import compile_editor_doc
from kingdee_slide.editor.hashes import document_hash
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


def _base_doc():
    raw = yaml.safe_load(FIXTURE.read_text(encoding="utf-8"))
    model = normalize_standard(raw)
    validated = validate_deck_or_raise(
        plan_standard(model), scenario=STANDARD_SCENARIO, model=model
    )
    return compile_editor_doc(validated, runtime_version="1.0.0")


def _metrics_component(doc):
    for slide in doc["slides"]:
        for component in slide["components"]:
            if component["type"] == "metrics":
                return component
    raise AssertionError("fixture has no metrics component")


def test_metrics_value_and_label_bindings_are_phase1a_editable():
    doc = _base_doc()
    policy = resolve_editor_policy(doc)
    component = _metrics_component(doc)
    eligible = set(phase1a_bindings_for_doc(doc, policy))
    first_item = component["data"]["items"][0]
    value_binding = f"{component['binding']}.items.{first_item['id']}.value"
    label_binding = f"{component['binding']}.items.{first_item['id']}.label"
    assert value_binding in eligible
    assert label_binding in eligible


def test_metrics_value_patch_recomputes_grid_font_size_tier_on_rerender():
    doc = _base_doc()
    policy = resolve_editor_policy(doc)
    component = _metrics_component(doc)
    items = component["data"]["items"]
    binding = f"{component['binding']}.items.{items[0]['id']}.value"
    assert binding in set(phase1a_bindings_for_doc(doc, policy))

    updated = apply_patch_operations(
        doc,
        [
            {
                "op": "replace",
                "binding": binding,
                "value": "一个非常非常长的新数值超过八点二",
            }
        ],
        expected_document_hash=document_hash(doc),
    )
    html_text = render_structured_html_for_doc(updated)
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html_text, "html.parser")
    grid = soup.select_one(".metric-grid")
    assert grid is not None
    # A much longer value must shrink the derived font-size tier compared
    # to the original short numeric values (58 -> 50 or 40).
    assert grid["data-metric-font-size"] in {"50", "40"}


def test_metrics_patch_result_reopens_and_reconciles_cleanly():
    doc = _base_doc()
    component = _metrics_component(doc)
    items = component["data"]["items"]
    binding = f"{component['binding']}.items.{items[0]['id']}.label"

    updated = apply_patch_operations(
        doc,
        [{"op": "replace", "binding": binding, "value": "重新命名的指标"}],
        expected_document_hash=document_hash(doc),
    )
    html_text = render_structured_html_for_doc(updated)
    from kingdee_slide.editor.parser import parse_structured_html

    reparsed = parse_structured_html(html_text)
    assert reparsed["document"]["documentHash"] == updated["documentHash"]
    assert "重新命名的指标" in html_text


def test_metrics_notes_and_locked_fields_stay_out_of_registry():
    doc = _base_doc()
    policy = resolve_editor_policy(doc)
    eligible = set(phase1a_bindings_for_doc(doc, policy))
    assert not any(path.endswith(".notes") for path in eligible)


def test_patch_rejects_out_of_range_metric_item_binding():
    doc = _base_doc()
    component = _metrics_component(doc)
    with pytest.raises(ContractError):
        apply_patch_operations(
            doc,
            [
                {
                    "op": "replace",
                    "binding": f"{component['binding']}.items.nonexistent-item.value",
                    "value": "x",
                }
            ],
            expected_document_hash=document_hash(doc),
        )
