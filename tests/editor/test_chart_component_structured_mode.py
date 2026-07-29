"""Regression test: bar-chart/donut-chart components must not crash
structured-mode compilation. Found while investigating Task 11B/11C
scope -- _projection_deck() unconditionally builds Component(source_refs=())
for its internal snapshot-comparison projection, but Component.__post_init__
requires non-empty source_refs for bar-chart/donut-chart, so compiling
*any* EditorDoc containing one of these component kinds into structured
mode crashed before ever reaching a real admission/eligibility decision.
"""

from __future__ import annotations

from pathlib import Path

import yaml

from kingdee_slide.editor.compiler import compile_editor_doc
from kingdee_slide.renderer.html import render_structured_html_for_doc
from kingdee_slide.scenarios.standard import STANDARD_SCENARIO
from kingdee_slide.scenarios.standard.normalize import normalize_standard
from kingdee_slide.scenarios.standard.plan import plan_standard
from kingdee_slide.validation.ir import validate_deck_or_raise


ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "tests" / "fixtures" / "standard-identity-v1.yaml"


def _doc_with_component(kind: str, data: dict):
    raw = yaml.safe_load(FIXTURE.read_text(encoding="utf-8"))
    for section in raw["sections"]:
        for slide in section.get("slides", []):
            for comp in slide.get("components", []):
                if comp.get("kind") == "metrics":
                    comp["kind"] = kind
                    comp["data"] = data
    model = normalize_standard(raw)
    validated = validate_deck_or_raise(
        plan_standard(model), scenario=STANDARD_SCENARIO, model=model
    )
    return compile_editor_doc(validated, runtime_version="1.0.0")


def test_bar_chart_component_compiles_and_renders_in_structured_mode():
    doc = _doc_with_component(
        "bar-chart",
        {
            "unit": "%",
            "items": [
                {"id": "bar-01", "label": "A项", "value": 42},
                {"id": "bar-02", "label": "B项", "value": 88, "display": "88 个"},
            ],
        },
    )
    component = next(
        component
        for slide in doc["slides"]
        for component in slide["components"]
        if component["type"] == "bar-chart"
    )
    assert component["sourceRefs"] == ["source-summary"]
    html_text = render_structured_html_for_doc(doc)
    assert "bar-chart-item" in html_text


def test_donut_chart_component_compiles_and_renders_in_structured_mode():
    doc = _doc_with_component(
        "donut-chart",
        {
            "unit": "%",
            "items": [
                {"id": "donut-01", "label": "A项", "value": 42},
                {"id": "donut-02", "label": "B项", "value": 58},
            ],
        },
    )
    html_text = render_structured_html_for_doc(doc)
    assert "donut-chart" in html_text
