from __future__ import annotations

import json
from typing import Any

from bs4 import BeautifulSoup, Tag

from kingdee_slide.canonical_json import canonical_json_bytes
from kingdee_slide.errors import ContractError

from .compiler import static_snapshot_for_doc
from .hashes import serialize_editor_doc_script_data
from .policy import load_snapshot_contract
from .types import EditorDoc, StaticSnapshot


_TYPE_ROLES = frozenset(
    {
        "cover-title",
        "page-title",
        "subtitle",
        "body",
        "heading",
        "label",
        "caption",
        "legal",
        "footer",
    }
)
_COVER_FIELDS = frozenset(
    {
        "title",
        "subtitle",
        "speaker",
        "department",
        "meeting_group",
        "edition",
        "date_location",
        "year",
        "classification",
    }
)


def _component_nodes(section: Tag) -> list[Tag]:
    return list(section.select("[data-component-role]"))


def _display_text(value: Any) -> str:
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, float):
        return f"{value:g}"
    return str(value)


def _binding_type_role(binding: dict[str, Any]) -> str:
    policy = binding["policyRef"]
    path = binding["path"]
    field = path.rsplit(".", 1)[-1]
    if policy == "cover-title":
        return "cover-title"
    if policy.endswith("-title"):
        return "page-title"
    if policy.endswith("-subtitle"):
        return "subtitle"
    if field in {"value", "display"}:
        return "heading"
    if field == "title":
        return "label" if policy == "icon-grid-data-v1" else "heading"
    if field in {"caption", "attribution"}:
        return "caption"
    return "body"


def _leaf_text_nodes(root: Tag) -> list[Tag]:
    return [
        node
        for node in root.find_all(True)
        if node.name not in {"script", "style"}
        and not node.find(True)
        and node.get_text(strip=True)
    ]


def _claim_visible_binding(
    *,
    soup: BeautifulSoup,
    root: Tag,
    binding: dict[str, Any],
    used: set[int],
    fallback_class: str,
) -> None:
    target_text = _display_text(binding["value"])
    candidates = [
        node
        for node in _leaf_text_nodes(root)
        if id(node) not in used and node.get_text(strip=True) == target_text
    ]
    if candidates:
        node = candidates[0]
    else:
        node = soup.new_tag("span")
        node["class"] = [fallback_class]
        node.string = target_text
        root.append(node)
    used.add(id(node))
    node["data-kd-binding"] = binding["path"]
    node["data-kd-policy"] = binding["policyRef"]
    expected_type_role = _binding_type_role(binding)
    actual_type_role = str(node.get("data-type-role", ""))
    if actual_type_role and actual_type_role != expected_type_role:
        raise ContractError(
            f"visible binding type role mismatch: {binding['path']}"
        )
    node["data-type-role"] = expected_type_role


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
    contract_attributes = frozenset(
        load_snapshot_contract()["attributeAllowlist"]
    )
    for section in sections:
        for node in [section, *section.find_all(True)]:
            preserve = set()
            if node is section:
                preserve.update(
                    {"id", "data-role", "data-layout", "data-surface"}
                )
            if node.has_attr("data-component-role"):
                preserve.add("data-component-role")
            if node.has_attr("data-layout") and node is not section:
                preserve.add("data-layout")
            if node.has_attr("data-type-role"):
                preserve.add("data-type-role")
            if node.has_attr("data-cover-field"):
                preserve.add("data-cover-field")
            for attribute in contract_attributes - preserve:
                if node.has_attr(attribute):
                    del node[attribute]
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

        used: set[int] = set()
        title_binding = snapshot_slide["bindings"][0]
        _claim_visible_binding(
            soup=soup,
            root=section,
            binding=title_binding,
            used=used,
            fallback_class="kd-visible-slide-title",
        )
        binding_index = 1
        if slide["subtitle"] is not None:
            subtitle_binding = snapshot_slide["bindings"][binding_index]
            agenda = section.select_one(".agenda-list")
            if agenda is not None:
                agenda["data-kd-binding"] = subtitle_binding["path"]
                agenda["data-kd-policy"] = subtitle_binding["policyRef"]
                agenda["data-type-role"] = _binding_type_role(
                    subtitle_binding
                )
                used.add(id(agenda))
            else:
                _claim_visible_binding(
                    soup=soup,
                    root=section,
                    binding=subtitle_binding,
                    used=used,
                    fallback_class="kd-visible-slide-subtitle",
                )
            binding_index += 1
        for component_node, component in zip(
            component_nodes,
            slide["components"],
            strict=True,
        ):
            prefix = f"{component['binding']}."
            for binding in snapshot_slide["bindings"][binding_index:]:
                if binding["path"].startswith(prefix):
                    _claim_visible_binding(
                        soup=soup,
                        root=component_node,
                        binding=binding,
                        used=used,
                        fallback_class="kd-visible-component-binding",
                    )
            binding_index += sum(
                binding["path"].startswith(prefix)
                for binding in snapshot_slide["bindings"][binding_index:]
            )
        section["data-kd-locked"] = "notes"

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
        for node in section.select("[data-kd-binding][data-kd-policy]"):
            path = str(node.get("data-kd-binding", ""))
            policy_ref = str(node.get("data-kd-policy", ""))
            if node.name == "img":
                raw_value = str(node.get("alt", ""))
            elif node.name == "section":
                raw_value = str(node.get("data-slide-title", ""))
            elif "agenda-list" in node.get("class", []):
                raw_value = "\n".join(
                    item.get_text(strip=True)
                    for item in node.select(".agenda-item .editable")
                )
            else:
                raw_value = node.get_text(strip=True)
            expected_type_role = _binding_type_role(
                {"path": path, "policyRef": policy_ref}
            )
            if str(node.get("data-type-role", "")) != expected_type_role:
                raise ContractError(
                    f"visible binding type role mismatch: {path}"
                )
            cover_field = node.get("data-cover-field")
            if cover_field is not None:
                expected_cover_field = path.rsplit(".", 1)[-1]
                if (
                    expected_cover_field not in {"title", "subtitle"}
                    or str(cover_field) != expected_cover_field
                ):
                    raise ContractError(
                        f"visible binding cover field mismatch: {path}"
                    )
            value: Any = raw_value
            if (
                policy_ref in {"bar-chart-data-v1", "donut-chart-data-v1"}
                and path.endswith(".value")
            ):
                try:
                    value = json.loads(raw_value)
                except (json.JSONDecodeError, RecursionError) as exc:
                    raise ContractError(
                        "structured numeric binding is not strict JSON"
                    ) from exc
            bindings.append(
                {
                    "path": path,
                    "policyRef": policy_ref,
                    "value": value,
                }
            )
        locked = []
        if section.has_attr("data-kd-locked"):
            locked.append(
                {
                    "key": str(section.get("data-kd-locked", "")),
                    "text": str(section.get("data-notes", "")),
                }
            )
        slide_id = str(section.get("id", ""))
        bindings.sort(
            key=lambda binding: (
                0
                if binding["path"] == f"{slide_id}.title"
                else 1
                if binding["path"] == f"{slide_id}.subtitle"
                else 2,
                binding["path"],
            )
        )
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
            {
                "path": str(section.get("id", "")),
                "name": "data-surface",
                "value": str(section.get("data-surface", "")),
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
        contract_attributes = frozenset(
            load_snapshot_contract()["attributeAllowlist"]
        )
        for node in [section, *section.find_all(True)]:
            present = contract_attributes.intersection(node.attrs)
            if node is section:
                allowed = {
                    "id",
                    "data-role",
                    "data-layout",
                    "data-surface",
                    "data-kd-binding",
                    "data-kd-policy",
                }
            elif node.has_attr("data-component-id"):
                allowed = {
                    "data-component-id",
                    "data-component-role",
                    "data-kd-binding",
                    "data-kd-policy",
                }
            elif node.has_attr("data-kd-binding"):
                allowed = {
                    "data-kd-binding",
                    "data-kd-policy",
                    "data-type-role",
                    "data-cover-field",
                }
            elif node.has_attr("data-layout"):
                allowed = {"data-layout"}
                if str(node.get("data-layout", "")) != str(
                    section.get("data-layout", "")
                ):
                    raise ContractError(
                        "nested structured data-layout does not match slide"
                    )
            else:
                allowed = {"data-type-role", "data-cover-field"}
            if node.has_attr("data-type-role") and str(
                node.get("data-type-role", "")
            ) not in _TYPE_ROLES:
                raise ContractError("unknown structured data-type-role")
            if node.has_attr("data-cover-field") and str(
                node.get("data-cover-field", "")
            ) not in _COVER_FIELDS:
                raise ContractError("unknown structured data-cover-field")
            unexpected = present - allowed
            if unexpected:
                raise ContractError(
                    "unexpected allowlisted structured attribute: "
                    f"{sorted(unexpected)[0]}"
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
