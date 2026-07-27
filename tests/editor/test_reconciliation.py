from __future__ import annotations

import copy
import importlib
import json

import pytest
from bs4 import BeautifulSoup

from kingdee_slide.editor.policy import resolve_editor_policy
from kingdee_slide.renderer.html import render_deck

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
    assert report.codes == ("integrity-error",)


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
    assert report.codes == ("integrity-error",)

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
