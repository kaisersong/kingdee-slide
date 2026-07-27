from __future__ import annotations

import json
import unicodedata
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


def _canonical_text(value: str) -> str:
    return unicodedata.normalize(
        "NFC",
        value.replace("\r\n", "\n").replace("\r", "\n"),
    )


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
        and node.get_text() != ""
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
        if id(node) not in used
        and _canonical_text(node.get_text()) == _canonical_text(target_text)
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
    node["data-type-role"] = expected_type_role
    if binding["path"].endswith((".title", ".subtitle")):
        cover = node.find_parent("section", attrs={"data-role": "cover"})
        if cover is not None:
            node["data-cover-field"] = binding["path"].rsplit(".", 1)[-1]


def _claim_visible_derived(
    *,
    root: Tag,
    derived: dict[str, Any],
    used: set[int],
) -> None:
    target_text = _display_text(derived["value"])
    candidates = [
        node
        for node in _leaf_text_nodes(root)
        if id(node) not in used
        and _canonical_text(node.get_text()) == _canonical_text(target_text)
    ]
    if not candidates:
        raise ContractError(
            f"structured derived value is not visible: {derived['path']}"
        )
    node = candidates[0]
    used.add(id(node))
    node["data-kd-binding"] = derived["path"]
    node["data-kd-derived-from"] = derived["derivedFrom"]
    node["data-type-role"] = "label"


def _locked_type_role(key: str) -> str:
    if key == "agenda-kicker":
        return "label"
    if key == "cover-year":
        return "cover-title"
    if key.startswith("cover-") and key != "cover-classification":
        return "subtitle"
    if key.startswith("legal-"):
        return "legal"
    return "footer"


def _claim_visible_locked(
    *,
    root: Tag,
    locked: dict[str, str],
    used: set[int],
) -> None:
    target_text = locked["text"]
    candidates = [
        node
        for node in _leaf_text_nodes(root)
        if id(node) not in used
        and _canonical_text(node.get_text()) == _canonical_text(target_text)
    ]
    if not candidates:
        raise ContractError(
            f"structured locked value is not visible: {locked['key']}"
        )
    node = candidates[0]
    used.add(id(node))
    node["data-kd-locked"] = locked["key"]
    node["data-type-role"] = _locked_type_role(locked["key"])
    if locked["key"].startswith("cover-"):
        node["data-cover-field"] = locked["key"][len("cover-") :]


def render_structured_shell(
    legacy_html: str,
    doc: EditorDoc,
    *,
    snapshot: StaticSnapshot | None = None,
) -> str:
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
    contract_attribute_order = tuple(
        load_snapshot_contract()["attributeAllowlist"]
    )
    contract_attributes = frozenset(contract_attribute_order)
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
            for attribute in (
                "data-type-role",
                "data-cover-field",
                "role",
                "aria-label",
            ):
                if node.has_attr(attribute):
                    preserve.add(attribute)
            for attribute in contract_attributes - preserve:
                if node.has_attr(attribute):
                    del node[attribute]
    for node in soup.select("[contenteditable]"):
        del node["contenteditable"]

    if snapshot is None:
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
        component_bindings = snapshot_slide["bindings"][binding_index:]
        for component_node, component in zip(
            component_nodes,
            slide["components"],
            strict=True,
        ):
            prefix = f"{component['binding']}."
            for binding in component_bindings:
                if binding["path"].startswith(prefix):
                    _claim_visible_binding(
                        soup=soup,
                        root=component_node,
                        binding=binding,
                        used=used,
                        fallback_class="kd-visible-component-binding",
                    )
        section["data-kd-locked"] = "notes"
        for derived in snapshot_slide["derived"]:
            _claim_visible_derived(
                root=section,
                derived=derived,
                used=used,
            )
        for locked in snapshot_slide["locked"]:
            if locked["key"] == "notes":
                continue
            _claim_visible_locked(
                root=section,
                locked=locked,
                used=used,
            )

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
    contract_attribute_order = tuple(
        load_snapshot_contract()["attributeAllowlist"]
    )
    contract_attributes = frozenset(contract_attribute_order)
    for node in soup.find_all(True):
        if (
            node.name == "section"
            and "slide" in node.get("class", [])
        ) or node.find_parent("section", class_="slide") is not None:
            continue
        present = contract_attributes.intersection(node.attrs)
        if (
            node.name == "div"
            and node.get("id") == "kingdee-static"
            and node.has_attr("data-kd-static-root")
        ):
            allowed = {"id"}
        elif (
            node.name == "script"
            and node.get("id") == "kingdee-doc"
            and node.get("type") == "application/json"
        ):
            allowed = {"id"}
        elif (
            node.name == "main"
            and "deck-viewport" in node.get("class", [])
            and node.get("aria-label") == "Kingdee presentation"
        ):
            allowed = {"aria-label"}
        else:
            allowed = set()
        unexpected = present - allowed
        if unexpected:
            raise ContractError(
                "unexpected allowlisted attribute outside structured slides: "
                f"{sorted(unexpected)[0]}"
            )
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
                    item.get_text()
                    for item in node.select(".agenda-item .editable")
                )
            else:
                raw_value = node.get_text()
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
        derived = []
        for node in section.select(
            "[data-kd-binding][data-kd-derived-from]:not([data-kd-policy])"
        ):
            path = str(node.get("data-kd-binding", ""))
            derived_from = str(node.get("data-kd-derived-from", ""))
            if str(node.get("data-type-role", "")) != "label":
                raise ContractError(
                    f"visible derived type role mismatch: {path}"
                )
            derived.append(
                {
                    "path": path,
                    "derivedFrom": derived_from,
                    "value": node.get_text(),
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
        for node in section.select("[data-kd-locked]"):
            key = str(node.get("data-kd-locked", ""))
            if key == "notes":
                raise ContractError("duplicate structured notes lock")
            expected_type_role = _locked_type_role(key)
            if str(node.get("data-type-role", "")) != expected_type_role:
                raise ContractError(
                    f"visible locked type role mismatch: {key}"
                )
            cover_field = node.get("data-cover-field")
            expected_cover_field = (
                key[len("cover-") :] if key.startswith("cover-") else None
            )
            if (
                expected_cover_field is None
                and cover_field is not None
            ) or (
                expected_cover_field is not None
                and str(cover_field) != expected_cover_field
            ):
                raise ContractError(
                    f"visible locked cover field mismatch: {key}"
                )
            locked.append({"key": key, "text": node.get_text()})
        attributes = []
        slide_position = len(slides) + 1
        for node_position, node in enumerate(
            [section, *section.find_all(True)],
            start=1,
        ):
            if node.has_attr("data-type-role") and str(
                node.get("data-type-role", "")
            ) not in _TYPE_ROLES:
                raise ContractError("unknown structured data-type-role")
            if node.has_attr("data-cover-field") and str(
                node.get("data-cover-field", "")
            ) not in _COVER_FIELDS:
                raise ContractError("unknown structured data-cover-field")
            for attribute in contract_attribute_order:
                if not node.has_attr(attribute):
                    continue
                if (
                    node is section
                    and attribute
                    in {"id", "data-role", "data-layout", "data-surface"}
                ):
                    path = str(section.get("id", ""))
                elif (
                    node.has_attr("data-component-id")
                    and attribute
                    in {"data-component-id", "data-component-role"}
                ):
                    path = str(node.get("data-component-id", ""))
                elif node.has_attr("data-kd-binding"):
                    path = str(node.get("data-kd-binding", ""))
                elif node.has_attr("data-kd-locked"):
                    path = (
                        f"locked.{slide_position:02d}."
                        f"{node.get('data-kd-locked', '')}"
                    )
                else:
                    path = (
                        f"node.{slide_position:02d}.{node_position:04d}"
                    )
                attributes.append(
                    {
                        "path": path,
                        "name": attribute,
                        "value": str(node.get(attribute, "")),
                    }
                )
        slides.append(
            {
                "id": str(section.get("id", "")),
                "role": str(section.get("data-role", "")),
                "layout": str(section.get("data-layout", "")),
                "components": components,
                "bindings": bindings,
                "derived": derived,
                "locked": locked,
                "attributes": attributes,
            }
        )
    return {"contractVersion": 1, "slides": slides}


def assert_snapshot_matches_doc(
    html_text: str,
    doc: EditorDoc,
    *,
    actual: StaticSnapshot | None = None,
) -> StaticSnapshot:
    expected = static_snapshot_for_doc(doc)
    if actual is None:
        actual = snapshot_from_html(html_text)
    if canonical_json_bytes(actual) != canonical_json_bytes(expected):
        raise ContractError("structured DOM StaticSnapshot does not match EditorDoc")
    return actual


__all__ = [
    "assert_snapshot_matches_doc",
    "render_structured_shell",
    "snapshot_from_html",
]
