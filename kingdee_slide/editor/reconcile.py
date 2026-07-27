from __future__ import annotations

import json
from typing import Any

from bs4 import BeautifulSoup, Tag

from kingdee_slide.canonical_json import canonical_json_bytes
from kingdee_slide.errors import ContractError

from .compiler import static_snapshot_for_doc
from .hashes import serialize_editor_doc_script_data
from .types import EditorDoc, StaticSnapshot


def _component_nodes(section: Tag) -> list[Tag]:
    return list(section.select("[data-component-role]"))


def render_structured_shell(legacy_html: str, doc: EditorDoc) -> str:
    soup = BeautifulSoup(legacy_html, "html.parser")
    if soup.body is None:
        raise ContractError("structured renderer requires an HTML body")
    sections = list(soup.select("section.slide"))
    if len(sections) != len(doc["slides"]):
        raise ContractError("structured renderer slide count mismatch")

    for selector in (
        ".edit-actions",
        "#present-btn",
        "#present-exit",
        "#present-counter",
        ".nav-dots",
        ".progress-bar",
    ):
        for node in soup.select(selector):
            node.decompose()
    for script in soup.find_all("script"):
        script.decompose()
    for node in soup.select(".editable"):
        classes = [name for name in node.get("class", []) if name != "editable"]
        if classes:
            node["class"] = classes
        elif node.has_attr("class"):
            del node["class"]
    for node in soup.select("[contenteditable]"):
        del node["contenteditable"]

    snapshot = static_snapshot_for_doc(doc)
    for section, slide, snapshot_slide in zip(
        sections,
        doc["slides"],
        snapshot["slides"],
        strict=True,
    ):
        component_nodes = _component_nodes(section)
        if len(component_nodes) != len(slide["components"]):
            raise ContractError(
                f"structured renderer component count mismatch: {slide['id']}"
            )
        for node, component in zip(
            component_nodes,
            slide["components"],
            strict=True,
        ):
            node["data-component-id"] = component["id"]

        contract_nodes = soup.new_tag("div")
        contract_nodes["class"] = ["kd-contract-nodes", "sr-only"]
        contract_nodes["aria-hidden"] = "true"
        for binding in snapshot_slide["bindings"]:
            node = soup.new_tag("span")
            node["class"] = ["kd-contract-binding"]
            node["data-kd-binding"] = binding["path"]
            node["data-kd-policy"] = binding["policyRef"]
            node.string = json.dumps(
                binding["value"],
                ensure_ascii=False,
                separators=(",", ":"),
                allow_nan=False,
            )
            contract_nodes.append(node)
        for locked in snapshot_slide["locked"]:
            node = soup.new_tag("span")
            node["class"] = ["kd-contract-locked"]
            node["data-kd-locked"] = locked["key"]
            node.string = locked["text"]
            contract_nodes.append(node)
        section.append(contract_nodes)

    stage = soup.select_one(".deck-stage")
    if stage is None:
        raise ContractError("structured renderer static root is missing")
    stage["id"] = "kingdee-static"
    stage["data-kd-static-root"] = "true"

    doc_script = soup.new_tag("script", id="kingdee-doc")
    doc_script["type"] = "application/json"
    doc_script.string = serialize_editor_doc_script_data(doc)
    soup.body.append(doc_script)
    return str(soup)


def snapshot_from_html(html_text: str) -> StaticSnapshot:
    soup = BeautifulSoup(html_text, "html.parser")
    slides: list[dict[str, Any]] = []
    for section in soup.select("section.slide"):
        components = [
            {
                "id": str(node.get("data-component-id", "")),
                "type": str(node.get("data-component-role", "")),
            }
            for node in _component_nodes(section)
        ]
        bindings: list[dict[str, Any]] = []
        for node in section.select(".kd-contract-binding"):
            try:
                value = json.loads(node.get_text())
            except json.JSONDecodeError as exc:
                raise ContractError("structured binding value is not strict JSON") from exc
            bindings.append(
                {
                    "path": str(node.get("data-kd-binding", "")),
                    "policyRef": str(node.get("data-kd-policy", "")),
                    "value": value,
                }
            )
        locked = [
            {
                "key": str(node.get("data-kd-locked", "")),
                "text": node.get_text(),
            }
            for node in section.select(".kd-contract-locked")
        ]
        attributes = [
            {
                "path": str(section.get("id", "")),
                "name": "id",
                "value": str(section.get("id", "")),
            },
            {
                "path": str(section.get("id", "")),
                "name": "data-role",
                "value": str(section.get("data-role", "")),
            },
            {
                "path": str(section.get("id", "")),
                "name": "data-layout",
                "value": str(section.get("data-layout", "")),
            },
        ]
        for component in components:
            attributes.extend(
                [
                    {
                        "path": component["id"],
                        "name": "data-component-id",
                        "value": component["id"],
                    },
                    {
                        "path": component["id"],
                        "name": "data-component-role",
                        "value": component["type"],
                    },
                ]
            )
        slides.append(
            {
                "id": str(section.get("id", "")),
                "role": str(section.get("data-role", "")),
                "layout": str(section.get("data-layout", "")),
                "components": components,
                "bindings": bindings,
                "derived": [],
                "locked": locked,
                "attributes": attributes,
            }
        )
    return {"contractVersion": 1, "slides": slides}


def assert_snapshot_matches_doc(html_text: str, doc: EditorDoc) -> StaticSnapshot:
    expected = static_snapshot_for_doc(doc)
    actual = snapshot_from_html(html_text)
    if canonical_json_bytes(actual) != canonical_json_bytes(expected):
        raise ContractError("structured DOM StaticSnapshot does not match EditorDoc")
    return actual


__all__ = [
    "assert_snapshot_matches_doc",
    "render_structured_shell",
    "snapshot_from_html",
]
