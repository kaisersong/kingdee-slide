from __future__ import annotations

import hashlib
import importlib
import json
import copy
from pathlib import Path

import pytest
from bs4 import BeautifulSoup

from kingdee_slide.canonical_json import canonical_json_bytes
from kingdee_slide.errors import ContractError
from kingdee_slide.editor.policy import resolve_editor_policy
from kingdee_slide.renderer.html import render_deck

from test_compiler import _validated_meeting, _validated_standard


ROOT = Path(__file__).resolve().parents[2]
PHASE1A_REGISTRY = (
    ROOT / "kingdee_slide/editor/phase1a-field-registry-v1.json"
)


def _doc_and_html(factory):
    validated = factory()
    html_text = render_deck(
        validated,
        editor_mode="structured",
        runtime_version="1.0.0",
    )
    soup = BeautifulSoup(html_text, "html.parser")
    script = soup.select_one("script#kingdee-doc")
    assert script is not None
    return json.loads(script.string or script.get_text()), html_text, soup


def test_phase1a_registry_and_shared_helper_are_present_and_digest_bound():
    bindings = importlib.import_module("kingdee_slide.editor.bindings")

    assert PHASE1A_REGISTRY.is_file()
    registry = json.loads(PHASE1A_REGISTRY.read_text(encoding="utf-8"))
    assert set(registry) == {"registryVersion", "rules", "registryDigest"}
    core = {
        "registryVersion": registry["registryVersion"],
        "rules": registry["rules"],
    }
    from kingdee_slide.canonical_json import canonical_json_bytes

    assert registry["registryDigest"] == (
        "sha256:" + hashlib.sha256(canonical_json_bytes(core)).hexdigest()
    )
    assert callable(bindings.phase1a_bindings_for_doc)


def _write_registry(path: Path, registry: dict) -> None:
    core = {
        "registryVersion": registry["registryVersion"],
        "rules": registry["rules"],
    }
    registry["registryDigest"] = (
        "sha256:" + hashlib.sha256(canonical_json_bytes(core)).hexdigest()
    )
    path.write_text(json.dumps(registry), encoding="utf-8")


def test_phase1a_registry_nested_shape_is_closed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    bindings = importlib.import_module("kingdee_slide.editor.bindings")
    registry = json.loads(PHASE1A_REGISTRY.read_text(encoding="utf-8"))
    registry["rules"]["components"]["statement"]["unexpected"] = True
    candidate = tmp_path / "registry.json"
    _write_registry(candidate, registry)
    monkeypatch.setattr(bindings, "_PHASE1A_REGISTRY", candidate)

    doc, _html, _soup = _doc_and_html(_validated_standard)

    with pytest.raises(ContractError):
        bindings.phase1a_bindings_for_doc(doc, resolve_editor_policy(doc))


def test_phase1a_component_fields_are_driven_by_registry(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    bindings = importlib.import_module("kingdee_slide.editor.bindings")
    registry = copy.deepcopy(
        json.loads(PHASE1A_REGISTRY.read_text(encoding="utf-8"))
    )
    registry["rules"]["components"]["statement"]["fields"] = ["emphasis"]
    candidate = tmp_path / "registry.json"
    _write_registry(candidate, registry)
    monkeypatch.setattr(bindings, "_PHASE1A_REGISTRY", candidate)

    doc, _html, _soup = _doc_and_html(_validated_standard)
    with pytest.raises(ContractError):
        bindings.phase1a_bindings_for_doc(
            doc,
            resolve_editor_policy(doc),
        )


def test_phase1a_registry_rejects_duplicate_nested_json_key(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    bindings = importlib.import_module("kingdee_slide.editor.bindings")
    registry = json.loads(PHASE1A_REGISTRY.read_text(encoding="utf-8"))
    candidate = tmp_path / "registry.json"
    _write_registry(candidate, registry)
    raw = candidate.read_text(encoding="utf-8")
    candidate.write_text(
        raw.replace(
            '"fields": ["text"]',
            '"fields": ["emphasis"], "fields": ["text"]',
            1,
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(bindings, "_PHASE1A_REGISTRY", candidate)
    doc, _html, _soup = _doc_and_html(_validated_standard)

    with pytest.raises(ContractError):
        bindings.phase1a_bindings_for_doc(
            doc,
            resolve_editor_policy(doc),
        )


def test_standard_cover_metadata_bindings_follow_renderer_business_order():
    bindings = importlib.import_module("kingdee_slide.editor.bindings")
    doc, _html, soup = _doc_and_html(_validated_standard)

    paths = [binding["path"] for binding in bindings.bindings_for_doc(doc)]
    cover = doc["slides"][0]
    expected = [
        cover["title"]["binding"],
        cover["subtitle"]["binding"],
        "metadata.speaker",
        "metadata.department",
        "metadata.meeting_group",
        "metadata.edition",
        "metadata.date_location",
    ]
    expected = [
        path
        for path in expected
        if not path.startswith("metadata.")
        or doc["metadata"].get(path.split(".", 1)[1]) not in {None, ""}
    ]

    assert paths[: len(expected)] == expected
    assert [
        str(node["data-kd-binding"])
        for node in soup.select(
            'section[data-role="cover"] [data-kd-binding][data-kd-policy]'
        )
    ][: len(expected)] == expected


def test_meeting_cover_metadata_bindings_follow_renderer_business_order():
    bindings = importlib.import_module("kingdee_slide.editor.bindings")
    doc, _html, soup = _doc_and_html(_validated_meeting)

    paths = [binding["path"] for binding in bindings.bindings_for_doc(doc)]
    cover = doc["slides"][0]
    expected = [
        "metadata.date_location",
        "metadata.year",
        cover["title"]["binding"],
        cover["subtitle"]["binding"],
        "metadata.meeting_group",
        "metadata.edition",
        "metadata.speaker",
        "metadata.department",
    ]
    expected = [
        path
        for path in expected
        if not path.startswith("metadata.")
        or doc["metadata"].get(path.split(".", 1)[1]) not in {None, ""}
    ]

    assert paths[: len(expected)] == expected
    assert [
        str(node["data-kd-binding"])
        for node in soup.select(
            'section[data-role="cover"] [data-kd-binding][data-kd-policy]'
        )
    ][: len(expected)] == expected


def test_phase1a_editable_subset_is_an_ordered_visual_binding_subset():
    bindings = importlib.import_module("kingdee_slide.editor.bindings")
    doc, _html, _soup = _doc_and_html(_validated_standard)
    policy = resolve_editor_policy(doc)

    visual = tuple(
        binding["path"] for binding in bindings.bindings_for_doc(doc)
    )
    editable = bindings.phase1a_bindings_for_doc(doc, policy)
    metrics_component_bindings = {
        component["binding"]
        for slide in doc["slides"]
        for component in slide["components"]
        if component["type"] == "metrics"
    }
    chart_component_bindings = {
        component["binding"]
        for slide in doc["slides"]
        for component in slide["components"]
        if component["type"] in {"bar-chart", "donut-chart"}
    }

    assert editable
    assert tuple(path for path in visual if path in set(editable)) == editable
    # Task 11A promoted metrics value/label to Phase 1A; bar-chart and
    # donut-chart remain data-only until their own adapters are
    # independently admitted (Task 11B/11C), matching the plan's
    # one-adapter-at-a-time governance.
    if metrics_component_bindings:
        assert any(
            path.startswith(f"{component_binding}.")
            for component_binding in metrics_component_bindings
            for path in editable
        )
    assert all(
        not any(
            path.startswith(f"{component_binding}.")
            for component_binding in chart_component_bindings
        )
        for path in editable
    )
    assert all("agenda" not in path for path in editable)
    assert all(not path.endswith(".notes") for path in editable)


def test_nonvisual_and_asset_reference_fields_never_become_text_bindings():
    bindings = importlib.import_module("kingdee_slide.editor.bindings")
    doc, _html, _soup = _doc_and_html(_validated_standard)
    paths = {binding["path"] for binding in bindings.bindings_for_doc(doc)}

    assert all(not path.endswith(".emphasis") for path in paths)
    assert all("assetId" not in path for path in paths)
    assert all("posterAssetId" not in path for path in paths)
    assert all("captionsAssetId" not in path for path in paths)


def test_locked_and_collection_member_markers_use_injective_reserved_ids():
    _doc, _html, soup = _doc_and_html(_validated_standard)

    assert not soup.select("[data-kd-locked]")
    locked_ids = [
        str(node["id"])
        for node in soup.select('[id^="kd-locked:"]')
    ]
    member_ids = [
        str(node["id"])
        for node in soup.select('[id^="kd-member:"]')
    ]
    assert locked_ids
    assert member_ids
    assert all(value.count(":") == 2 for value in locked_ids + member_ids)
    assert len(set(locked_ids + member_ids)) == len(locked_ids + member_ids)


def test_every_registered_visual_binding_occurs_exactly_once_in_dom():
    bindings = importlib.import_module("kingdee_slide.editor.bindings")
    doc, _html, soup = _doc_and_html(_validated_standard)
    expected = [binding["path"] for binding in bindings.bindings_for_doc(doc)]
    actual = [
        str(node["data-kd-binding"])
        for node in soup.select("[data-kd-binding][data-kd-policy]")
    ]

    assert actual == expected
    assert len(actual) == len(set(actual))
