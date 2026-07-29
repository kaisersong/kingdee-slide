from __future__ import annotations

import copy
import importlib
import json
from pathlib import Path
from typing import Any

import pytest

from kingdee_slide.errors import ContractError


FIXTURES = Path(__file__).with_name("fixtures")


def _fixture(name: str = "minimal-editor-doc.json") -> dict[str, Any]:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def _source_binding_map(document: dict[str, Any]) -> dict[str, tuple[str, ...]]:
    try:
        module = importlib.import_module("kingdee_slide.editor.source_map")
    except ModuleNotFoundError:
        module = None
    function = getattr(module, "source_binding_map", None) if module is not None else None
    assert callable(function), "source_binding_map must exist as the v1 actual-map authority"
    return function(document)


def _source_record(source_id: str) -> dict[str, Any]:
    record = copy.deepcopy(_fixture()["sources"][0])
    record["id"] = source_id
    record["fieldPath"] = f"external.{source_id}"
    return record


def test_source_binding_map_has_the_canonical_slide_only_fixture_mapping():
    assert _source_binding_map(_fixture()) == {
        "slide-performance.title": ("source-quarterly-review",),
    }


def test_slide_source_refs_do_not_inherit_into_component_leaf_bindings():
    document = _fixture()

    assert _source_binding_map(document) == {
        "slide-performance.title": ("source-quarterly-review",),
    }


def test_slide_source_refs_apply_to_both_registered_slide_text_leaves():
    document = _fixture()
    document["slides"][0]["subtitle"] = {
        "value": "聚焦增长引擎",
        "binding": "slide-performance.subtitle",
        "policyRef": "content-subtitle",
    }

    assert _source_binding_map(document) == {
        "slide-performance.subtitle": ("source-quarterly-review",),
        "slide-performance.title": ("source-quarterly-review",),
    }


def test_component_source_refs_do_not_inherit_into_slide_leaf_bindings():
    document = _fixture()
    document["slides"][0]["sourceRefs"] = []
    document["slides"][0]["components"][0]["sourceRefs"] = [
        "source-quarterly-review"
    ]

    assert _source_binding_map(document) == {
        "component-kpis.items.metric-revenue.label": ("source-quarterly-review",),
        "component-kpis.items.metric-revenue.value": ("source-quarterly-review",),
    }


def test_component_source_refs_apply_to_registered_top_level_scalar_leaves():
    document = _fixture()
    document["slides"][0]["sourceRefs"] = []
    document["slides"][0]["components"][0]["data"] = {"score": 18}
    document["slides"][0]["components"][0]["sourceRefs"] = [
        "source-quarterly-review"
    ]

    assert _source_binding_map(document) == {
        "component-kpis.score": ("source-quarterly-review",),
    }


def test_parent_and_child_source_refs_keep_distinct_sources_in_exact_owner_maps():
    document = _fixture()
    document["sources"].append(_source_record("source-kpi"))
    document["slides"][0]["components"][0]["sourceRefs"] = ["source-kpi"]

    assert _source_binding_map(document) == {
        "component-kpis.items.metric-revenue.label": ("source-kpi",),
        "component-kpis.items.metric-revenue.value": ("source-kpi",),
        "slide-performance.title": ("source-quarterly-review",),
    }


def test_shared_source_can_fan_out_to_distinct_parent_and_child_owner_leaves():
    document = _fixture()
    document["slides"][0]["components"][0]["sourceRefs"] = [
        "source-quarterly-review"
    ]

    assert _source_binding_map(document) == {
        "component-kpis.items.metric-revenue.label": ("source-quarterly-review",),
        "component-kpis.items.metric-revenue.value": ("source-quarterly-review",),
        "slide-performance.title": ("source-quarterly-review",),
    }


def test_source_binding_map_rejects_unreferenced_source_records():
    document = _fixture()
    document["slides"][0]["sourceRefs"] = []

    with pytest.raises(ContractError, match="unreferenced|source"):
        _source_binding_map(document)


def test_source_binding_map_rejects_duplicate_source_record_ids_directly():
    document = _fixture()
    document["sources"].append(copy.deepcopy(document["sources"][0]))

    with pytest.raises(ContractError, match="duplicate source"):
        _source_binding_map(document)


def test_source_binding_map_rejects_source_refs_on_owner_without_registered_leaf():
    document = _fixture()
    document["slides"][0]["components"][0]["data"] = {"nested": {"value": 18}}
    document["slides"][0]["components"][0]["sourceRefs"] = [
        "source-quarterly-review"
    ]

    with pytest.raises(ContractError, match="leaf|source"):
        _source_binding_map(document)


def test_nested_non_items_data_stays_locked_and_does_not_create_implicit_binding():
    document = _fixture()
    document["slides"][0]["components"][0]["data"] = {
        "nested": {"value": 18},
    }

    assert _source_binding_map(document) == {
        "slide-performance.title": ("source-quarterly-review",),
    }


def test_slide_source_refs_do_not_inherit_into_another_slide_owner():
    document = _fixture()
    second_slide = copy.deepcopy(document["slides"][0])
    second_slide["id"] = "slide-second"
    second_slide["semanticKey"] = "second-summary"
    second_slide["title"]["binding"] = "slide-second.title"
    second_slide["components"] = []
    second_slide["sourceRefs"] = []
    document["slides"].append(second_slide)

    assert _source_binding_map(document) == {
        "slide-performance.title": ("source-quarterly-review",),
    }


@pytest.mark.parametrize("field", ["badKey", "_private", "a" * 65])
def test_non_bindable_component_field_segments_stay_locked(field: str):
    document = _fixture()
    document["slides"][0]["sourceRefs"] = []
    document["slides"][0]["components"][0]["data"] = {field: 18}
    document["slides"][0]["components"][0]["sourceRefs"] = [
        "source-quarterly-review"
    ]

    with pytest.raises(ContractError, match="leaf|source"):
        _source_binding_map(document)


def test_asset_id_stays_locked_and_cannot_be_the_only_source_backed_leaf():
    document = _fixture("editor-doc-with-sidecar.json")
    document["sources"] = [_source_record("source-video")]
    document["slides"][0]["components"][0]["sourceRefs"] = ["source-video"]

    with pytest.raises(ContractError, match="leaf|assetId|source"):
        _source_binding_map(document)


def test_source_binding_map_sorts_bindings_and_source_ids_deterministically():
    document = _fixture()
    document["sources"].append(_source_record("source-alpha"))
    document["slides"][0]["sourceRefs"] = []
    document["slides"][0]["components"][0]["sourceRefs"] = [
        "source-quarterly-review",
        "source-alpha",
    ]

    actual = _source_binding_map(document)

    assert list(actual) == sorted(actual)
    assert actual == {
        "component-kpis.items.metric-revenue.label": (
            "source-alpha",
            "source-quarterly-review",
        ),
        "component-kpis.items.metric-revenue.value": (
            "source-alpha",
            "source-quarterly-review",
        ),
    }


@pytest.mark.parametrize(
    "mutator",
    [
        lambda document: document["slides"][0].__setitem__(
            "sourceRefs", ["unknown-source"]
        ),
        lambda document: document["slides"][0]["components"][0].__setitem__(
            "sourceRefs", ["source-quarterly-review", "source-quarterly-review"]
        ),
    ],
)
def test_source_binding_map_mapping_failures_raise_contract_error_not_container_errors(mutator):
    document = _fixture()
    mutator(document)

    with pytest.raises(ContractError):
        _source_binding_map(document)
