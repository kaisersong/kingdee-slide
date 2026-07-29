from __future__ import annotations

import copy
import hashlib
import importlib
import json
from dataclasses import replace
from pathlib import Path
from urllib.parse import quote

import pytest
from bs4 import BeautifulSoup

from kingdee_slide.editor.policy import resolve_editor_policy
from kingdee_slide.errors import ContractError
from kingdee_slide.ir import Component
from kingdee_slide.media import canonical_bundle_id
from kingdee_slide.renderer.html import render_deck
from kingdee_slide.scenarios.standard import STANDARD_SCENARIO
from kingdee_slide.validation.html import validate_html_text
from kingdee_slide.validation.ir import validate_deck_or_raise

from test_compiler import _validated_standard


def _doc_html_soup():
    validated = _validated_standard()
    html_text = render_deck(
        validated,
        editor_mode="structured",
        runtime_version="1.0.0",
    )
    soup = BeautifulSoup(html_text, "html.parser")
    script = soup.select_one("script#kingdee-doc")
    assert script is not None
    doc = json.loads(script.string or script.get_text())
    return doc, html_text, soup


def _reconcile(doc, html_text):
    module = importlib.import_module("kingdee_slide.editor.reconcile")
    assert callable(module.reconcile_editor_doc_and_dom)
    return module.reconcile_editor_doc_and_dom(
        doc,
        html_text,
        resolve_editor_policy(doc),
    )


def test_public_dom_and_asset_reconciliation_interfaces_exist_and_pass():
    doc, html_text, _soup = _doc_html_soup()
    assets = importlib.import_module("kingdee_slide.editor.assets")

    dom_report = _reconcile(doc, html_text)
    asset_report = assets.reconcile_assets(
        doc,
        html_text,
        package_root=None,
    )

    assert dom_report.ok, dom_report.to_dict()
    assert asset_report.ok, asset_report.to_dict()


@pytest.mark.parametrize(
    "mutate",
    [
        lambda soup: soup.select_one("[data-kd-binding]").__setitem__(
            "data-kd-binding", "tampered.binding"
        ),
        lambda soup: soup.select_one("[data-kd-binding]").__setitem__(
            "data-kd-policy", "agenda-title"
        ),
        lambda soup: soup.select_one("[data-component-id]").__setitem__(
            "data-component-id", "component-tampered"
        ),
        lambda soup: soup.select_one("section.slide").__setitem__(
            "contenteditable", "true"
        ),
        lambda soup: soup.select_one("[data-kd-derived-from]").__setitem__(
            "contenteditable", "true"
        ),
        lambda soup: soup.select_one("[data-component-id]").__setitem__(
            "onerror", "alert(1)"
        ),
    ],
)
def test_dom_contract_tamper_returns_one_integrity_error(mutate):
    doc, _html_text, soup = _doc_html_soup()
    mutate(soup)

    report = _reconcile(doc, str(soup))

    assert not report.ok
    assert tuple(issue.code for issue in report.fatal) == (
        "integrity-error",
    )


def test_hidden_template_binding_and_duplicate_reserved_roots_are_rejected():
    doc, _html_text, soup = _doc_html_soup()
    template = soup.new_tag("template")
    hidden = soup.new_tag("span")
    hidden["data-kd-binding"] = doc["slides"][0]["title"]["binding"]
    hidden["data-kd-policy"] = doc["slides"][0]["title"]["policyRef"]
    hidden.string = doc["slides"][0]["title"]["value"]
    template.append(hidden)
    soup.body.append(template)

    report = _reconcile(doc, str(soup))
    assert tuple(issue.code for issue in report.fatal) == (
        "integrity-error",
    )

    _doc, _html_text, soup = _doc_html_soup()
    duplicate = soup.new_tag("div", id="kingdee-static-copy")
    duplicate["data-kd-static-root"] = "true"
    soup.body.append(duplicate)
    report = _reconcile(doc, str(soup))
    assert report.codes == ("integrity-error",)


def test_component_root_and_nested_surface_tamper_are_rejected():
    doc, _html_text, soup = _doc_html_soup()
    root = soup.select_one("[data-component-id]")
    assert root is not None
    root.name = "aside"
    assert _reconcile(doc, str(soup)).codes == ("integrity-error",)

    doc, _html_text, soup = _doc_html_soup()
    nested = soup.select_one("[data-component-id] *")
    assert nested is not None
    nested["data-unknown-structural"] = "1"
    assert _reconcile(doc, str(soup)).codes == ("integrity-error",)

    doc, _html_text, soup = _doc_html_soup()
    leaf = next(
        node
        for node in soup.select("[data-component-id] *")
        if not node.find(True) and node.get_text()
    )
    leaf.string = "nested-visible-tamper"
    assert _reconcile(doc, str(soup)).codes == ("integrity-error",)


def test_collection_member_id_move_and_collision_are_rejected():
    doc, _html_text, soup = _doc_html_soup()
    members = soup.select('[id^="kd-member:"]')
    assert len(members) >= 2
    members[1]["id"] = members[0]["id"]

    report = _reconcile(doc, str(soup))

    assert report.codes == ("integrity-error",)


def test_reconciliation_does_not_mutate_inputs():
    doc, html_text, _soup = _doc_html_soup()
    original = copy.deepcopy(doc)

    report = _reconcile(doc, html_text)

    assert report.ok
    assert doc == original
    assert html_text == str(html_text)


def test_empty_foreign_url_slot_is_rejected_by_both_reconcilers():
    doc, _html_text, soup = _doc_html_soup()
    foreign = soup.new_tag("iframe")
    foreign["src"] = ""
    soup.select_one("[data-kd-static-root]").append(foreign)
    tampered = str(soup)
    assets = importlib.import_module("kingdee_slide.editor.assets")

    dom_report = _reconcile(doc, tampered)
    asset_report = assets.reconcile_assets(
        doc,
        tampered,
        package_root=None,
    )

    assert dom_report.codes == ("integrity-error",)
    assert asset_report.codes == ("integrity-error",)


@pytest.mark.parametrize("import_value", ('""', '" "'))
def test_empty_css_import_is_rejected_by_asset_reconciler(
    import_value: str,
):
    doc, _html_text, soup = _doc_html_soup()
    style = soup.new_tag("style")
    style.string = f"@import {import_value};"
    soup.head.append(style)
    assets = importlib.import_module("kingdee_slide.editor.assets")

    report = assets.reconcile_assets(
        doc,
        str(soup),
        package_root=None,
    )

    assert report.codes == ("integrity-error",)


def test_html_validation_preserves_public_integrity_error_code():
    _doc, _html_text, soup = _doc_html_soup()
    soup.select_one("[data-kd-binding]")["data-kd-binding"] = "tampered.path"

    report = validate_html_text(str(soup))

    assert tuple(issue.code for issue in report.fatal) == (
        "integrity-error",
    )


def _sidecar_artifact(
    tmp_path: Path,
    *,
    deck_file: str = "deck.html",
):
    base = _validated_standard()
    payload = b"canonical-video-payload"
    digest = hashlib.sha256(payload).hexdigest()
    manifest_core = {
        "schema_version": "1.0",
        "deck_file": deck_file,
        "inline_image_max_bytes": 512 * 1024,
        "assets": [
            {
                "role": "video",
                "path": f"videos/{digest}.mp4",
                "mime_type": "video/mp4",
                "byte_size": len(payload),
                "sha256": digest,
                "source_name": "video.mp4",
            }
        ],
    }
    bundle_id = canonical_bundle_id(manifest_core)
    sidecar_name = f"{Path(deck_file).stem}.assets"
    encoded_sidecar = quote(sidecar_name, safe=".-_")
    media_url = (
        f"./{encoded_sidecar}/{bundle_id}/videos/{digest}.mp4"
    )
    slides = list(base.deck.slides)
    slide_index = next(
        index
        for index, slide in enumerate(slides)
        if slide.id == "slide-actions"
    )
    slide = slides[slide_index]
    components = list(slide.components)
    components[0] = Component(
        id=components[0].id,
        kind="video",
        data={"src": media_url, "alt": "产品演示"},
        source_refs=components[0].source_refs,
    )
    slides[slide_index] = replace(slide, components=tuple(components))
    manifest = {**manifest_core, "bundle_id": bundle_id}
    validated = validate_deck_or_raise(
        replace(
            base.deck,
            slides=tuple(slides),
            metadata={
                **base.deck.metadata,
                "media_manifest": (
                    f"./{encoded_sidecar}/{bundle_id}/media-manifest.json"
                ),
                "media_bundle_id": bundle_id,
                "media_deck_file": deck_file,
                "_editor_media_manifest": manifest,
            },
        ),
        scenario=STANDARD_SCENARIO,
        model=None,
    )
    html_text = render_deck(
        validated,
        editor_mode="structured",
        runtime_version="1.0.0",
    )
    soup = BeautifulSoup(html_text, "html.parser")
    script = soup.select_one("script#kingdee-doc")
    assert script is not None
    doc = json.loads(script.string or script.get_text())
    bundle_root = tmp_path / sidecar_name / bundle_id
    media_path = bundle_root / f"videos/{digest}.mp4"
    media_path.parent.mkdir(parents=True)
    media_path.write_bytes(payload)
    manifest_path = bundle_root / "media-manifest.json"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    return doc, html_text, manifest, manifest_path


def test_public_asset_reconciliation_accepts_canonical_encoded_sidecar_name(
    tmp_path: Path,
):
    assets = importlib.import_module("kingdee_slide.editor.assets")
    doc, html_text, _manifest, _manifest_path = _sidecar_artifact(
        tmp_path,
        deck_file="经营 汇报.html",
    )

    report = assets.reconcile_assets(
        doc,
        html_text,
        package_root=tmp_path,
    )

    assert report.ok, report.to_dict()


def test_public_asset_reconciliation_rejects_duplicate_manifest_json_key(
    tmp_path: Path,
):
    assets = importlib.import_module("kingdee_slide.editor.assets")
    doc, html_text, manifest, manifest_path = _sidecar_artifact(tmp_path)
    assert assets.reconcile_assets(
        doc,
        html_text,
        package_root=tmp_path,
    ).ok
    canonical = json.dumps(manifest)
    manifest_path.write_text(
        '{"deck_file":"evil.html",' + canonical[1:],
        encoding="utf-8",
    )

    report = assets.reconcile_assets(
        doc,
        html_text,
        package_root=tmp_path,
    )

    assert report.codes == ("integrity-error",)


@pytest.mark.parametrize(
    "drift",
    (
        "mime",
        "source-name",
        "filename",
        "extension",
        "deck-file",
    ),
)
def test_sidecar_reconciliation_rejects_coherently_rehashed_manifest_drift(
    tmp_path: Path,
    drift: str,
):
    assets_module = importlib.import_module("kingdee_slide.editor.assets")
    payload = b"canonical-video-payload"
    digest = hashlib.sha256(payload).hexdigest()
    filename_digest = "f" * 64 if drift == "filename" else digest
    extension = "MP4" if drift == "extension" else "mp4"
    entry = {
        "role": "video",
        "path": f"videos/{filename_digest}.{extension}",
        "mime_type": "video/webm" if drift == "mime" else "video/mp4",
        "byte_size": len(payload),
        "sha256": digest,
        "source_name": (
            "unsafe\x00.mp4" if drift == "source-name" else "video.mp4"
        ),
    }
    core = {
        "schema_version": "1.0",
        "deck_file": "other.html" if drift == "deck-file" else "deck.html",
        "inline_image_max_bytes": 512 * 1024,
        "assets": [entry],
    }
    bundle_id = canonical_bundle_id(core)
    bundle_root = tmp_path / "deck.assets" / bundle_id
    media_path = bundle_root / entry["path"]
    media_path.parent.mkdir(parents=True)
    media_path.write_bytes(payload)
    (bundle_root / "media-manifest.json").write_text(
        json.dumps({**core, "bundle_id": bundle_id}),
        encoding="utf-8",
    )
    asset = {
        "id": "asset-video-" + digest[:12],
        "kind": "video",
        "url": f"./deck.assets/{bundle_id}/{entry['path']}",
        "contentHash": f"sha256:{digest}",
        "sizeBytes": len(payload),
        "bundleId": bundle_id,
        "manifestRef": (
            f"./deck.assets/{bundle_id}/media-manifest.json"
        ),
        "sidecar": True,
    }

    with pytest.raises(ContractError):
        assets_module._assert_sidecar_assets([asset], tmp_path)
