import json
from pathlib import Path


FIXTURES = Path(__file__).with_name("fixtures")


def load_fixture(name: str) -> dict[str, object]:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def test_editor_doc_fixture_uses_canonical_chart_type_names():
    document = load_fixture("minimal-editor-doc.json")
    component_types = {
        component["type"]
        for slide in document["slides"]
        for component in slide["components"]
    }

    assert {"metrics", "bar-chart", "donut-chart"} <= component_types
    assert "metric-cards" not in component_types
    assert "bar" not in component_types
    assert "donut" not in component_types


def test_sidecar_asset_fixture_has_single_authoritative_media_mapping():
    document = load_fixture("editor-doc-with-sidecar.json")
    assets = document["assets"]
    video = document["slides"][0]["components"][0]

    assert len(assets) == 1
    assert video["data"]["assetId"] == assets[0]["id"]
    assert "media" not in document
    assert not {
        "media_manifest",
        "media_bundle_id",
        "media_deck_file",
    } & set(document["metadata"])


def test_editor_doc_source_names_are_camel_case_only():
    document = load_fixture("minimal-editor-doc.json")
    source = document["sources"][0]

    assert set(source) == {
        "id",
        "fieldPath",
        "sourceExcerpt",
        "transform",
        "legacyTransform",
        "verified",
        "qualifiers",
        "missing",
    }
