from __future__ import annotations

import base64
import json
import re
import unicodedata
from collections.abc import Mapping
from typing import Any

from bs4 import BeautifulSoup, NavigableString, Tag

from kingdee_slide.canonical_json import canonical_json_bytes
from kingdee_slide.errors import ContractError
from kingdee_slide.ir import COMPONENT_COLLECTION_FIELDS
from kingdee_slide.validation.issues import Issue, ValidationReport

from .compiler import static_snapshot_for_doc
from .hashes import serialize_editor_doc_script_data
from .policy import (
    load_snapshot_contract,
    resolve_editor_policy,
    validate_static_snapshot,
)
from .schema import _decode_editor_doc_json, validate_editor_doc
from .source_map import iter_component_leaf_bindings
from .types import EditorDoc, EditorPolicy, StaticSnapshot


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
_MEMBER_SELECTORS = {
    "bullet-list": "li",
    "info-cards": ".info-card",
    "metrics": ".metric",
    "bar-chart": ".bar-chart-item",
    "donut-chart": ".donut-chart-legend-item",
    "comparison": ".comparison-column",
    "process": ".sequence-step",
    "timeline": ".sequence-step",
    "matrix": ".matrix-cell",
    "icon-grid": ".icon-grid-item",
    "icon-feature-list": ".icon-feature-item",
}
_URL_ATTRIBUTES = frozenset(
    {"src", "srcset", "poster", "href", "xlink:href", "data"}
)
_STRICT_DECIMAL_YEAR = re.compile(r"(?:19|20)\d{2}")


def _pair_id(prefix: str, owner: str, key: str) -> str:
    def encode(value: str) -> str:
        return base64.urlsafe_b64encode(value.encode("utf-8")).decode(
            "ascii"
        ).rstrip("=")

    return f"{prefix}:{encode(owner)}:{encode(key)}"


def _decode_pair_id(value: str, prefix: str) -> tuple[str, str]:
    parts = value.split(":")
    if len(parts) != 3 or parts[0] != prefix:
        raise ContractError(f"invalid {prefix} identity")

    def decode(encoded: str) -> str:
        if not encoded or "=" in encoded:
            raise ContractError(f"invalid {prefix} identity encoding")
        try:
            raw = base64.b64decode(
                encoded + "=" * (-len(encoded) % 4),
                altchars=b"-_",
                validate=True,
            )
            decoded = raw.decode("utf-8")
        except (ValueError, UnicodeError) as exc:
            raise ContractError(
                f"invalid {prefix} identity encoding"
            ) from exc
        if _pair_id(prefix, decoded, "x").split(":")[1] != encoded:
            raise ContractError(f"noncanonical {prefix} identity encoding")
        return decoded

    return decode(parts[1]), decode(parts[2])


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
    if path == "metadata.year":
        return "cover-title"
    if path.startswith("metadata."):
        return "subtitle"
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
    path = binding["path"]
    if path.startswith("metadata."):
        field = path.split(".", 1)[1]
        candidates = [
            node
            for node in root.select(f'[data-cover-field="{field}"]')
            if id(node) not in used
            and _canonical_text(node.get_text())
            == _canonical_text(target_text)
        ]
    else:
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
    if path.startswith("metadata."):
        node["data-cover-field"] = path.split(".", 1)[1]
    elif path.endswith((".title", ".subtitle")):
        cover = node.find_parent("section", attrs={"data-role": "cover"})
        if cover is not None:
            node["data-cover-field"] = path.rsplit(".", 1)[-1]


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
    node["id"] = _pair_id(
        "kd-locked",
        str(root.get("id", "")),
        locked["key"],
    )
    node["data-type-role"] = _locked_type_role(locked["key"])
    if locked["key"].startswith("cover-"):
        node["data-cover-field"] = locked["key"][len("cover-") :]


def _decorate_collection_members(
    component_node: Tag,
    component: Mapping[str, Any],
) -> None:
    collection_fields = COMPONENT_COLLECTION_FIELDS.get(
        str(component["type"]),
        (),
    )
    collections = [
        component["data"].get(field)
        for field in collection_fields
        if isinstance(component["data"].get(field), list)
    ]
    if not collections:
        return
    if len(collections) != 1:
        raise ContractError("structured component collection is ambiguous")
    members = collections[0]
    selector = _MEMBER_SELECTORS.get(str(component["type"]))
    if selector is None:
        raise ContractError("structured component member selector is missing")
    nodes = list(component_node.select(selector))
    if len(nodes) != len(members):
        raise ContractError("structured component member count mismatch")
    for node, member in zip(nodes, members, strict=True):
        if not isinstance(member, Mapping) or not isinstance(
            member.get("id"),
            str,
        ):
            raise ContractError("structured component member id is missing")
        node["id"] = _pair_id(
            "kd-member",
            str(component["id"]),
            member["id"],
        )


def _decorate_component_assets(
    soup: BeautifulSoup,
    component_node: Tag,
    component: Mapping[str, Any],
) -> None:
    data = component["data"]
    if component["type"] == "image" and "assetId" in data:
        images = component_node.select("img[src]")
        if len(images) != 1:
            raise ContractError("structured image asset slot mismatch")
        images[0]["data-kd-asset-id"] = str(data["assetId"])
    if component["type"] != "video":
        return
    videos = component_node.select("video")
    if len(videos) != 1:
        raise ContractError("structured video asset slot mismatch")
    video = videos[0]
    if "assetId" in data:
        source = soup.new_tag("source")
        source["src"] = str(video.get("src", ""))
        source["data-kd-asset-id"] = str(data["assetId"])
        if not source["src"]:
            raise ContractError("structured video source is missing")
        del video["src"]
        video.insert(0, source)
    if "posterAssetId" in data:
        if not video.get("poster"):
            raise ContractError("structured video poster is missing")
        video["data-kd-asset-id"] = str(data["posterAssetId"])
    if "captionsAssetId" in data:
        tracks = video.select("track[src]")
        if len(tracks) != 1:
            raise ContractError("structured captions slot mismatch")
        tracks[0]["data-kd-asset-id"] = str(data["captionsAssetId"])


def _append_no_js_fallback(soup: BeautifulSoup) -> None:
    if soup.body is None:
        raise ContractError("structured body is missing")
    noscript = soup.new_tag("noscript")
    style = soup.new_tag("style", id="kingdee-fallback")
    style["data-kd-fallback-root"] = "true"
    style.string = """
html, body {
  width: 100% !important;
  height: auto !important;
  min-height: 100% !important;
  overflow: auto !important;
}
.deck-viewport {
  position: static !important;
  inset: auto !important;
  overflow: visible !important;
  touch-action: auto !important;
}
.deck-stage {
  position: static !important;
  left: auto !important;
  top: auto !important;
  width: 1280px !important;
  height: auto !important;
  margin: 0 auto !important;
  transform: none !important;
  box-shadow: none !important;
}
.slide {
  position: relative !important;
  inset: auto !important;
  display: block !important;
  visibility: visible !important;
  pointer-events: auto !important;
  margin: 0 auto 24px !important;
}
.slide .slide-shell { animation: none !important; }
"""
    noscript.append(style)
    soup.body.append(noscript)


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
    for slide_index, (section, slide, snapshot_slide) in enumerate(
        zip(
            sections,
            doc["slides"],
            snapshot["slides"],
            strict=True,
        )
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
            _decorate_collection_members(node, component)
            _decorate_component_assets(soup, node, component)

        used: set[int] = set()
        binding_owners: dict[str, Tag] = {}
        for component_index, (node, component) in enumerate(
            zip(
                component_nodes,
                slide["components"],
                strict=True,
            )
        ):
            for path, _ in iter_component_leaf_bindings(
                component["data"],
                component_binding=component["binding"],
                path=(
                    f"$.slides[{slide_index}].components"
                    f"[{component_index}].data"
                ),
            ):
                binding_owners[path] = node
        subtitle_path = (
            slide["subtitle"]["binding"]
            if slide["subtitle"] is not None
            else None
        )
        for binding in snapshot_slide["bindings"]:
            owner = binding_owners.get(binding["path"], section)
            agenda = (
                section.select_one(".agenda-list")
                if binding["path"] == subtitle_path
                and slide["role"] == "agenda"
                else None
            )
            if agenda is not None:
                agenda["data-kd-binding"] = binding["path"]
                agenda["data-kd-policy"] = binding["policyRef"]
                agenda["data-type-role"] = _binding_type_role(binding)
                used.add(id(agenda))
            else:
                _claim_visible_binding(
                    soup=soup,
                    root=owner,
                    binding=binding,
                    used=used,
                    fallback_class=(
                        "kd-visible-component-binding"
                        if owner is not section
                        else "kd-visible-slide-binding"
                    ),
                )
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
        section.attrs.pop("aria-hidden", None)
        if not str(section.get("aria-label", "")).strip():
            section["aria-label"] = str(slide["title"]["value"])

    stage = soup.select_one(".deck-stage")
    if stage is None:
        raise ContractError("structured renderer static root is missing")
    stage["id"] = "kingdee-static"
    stage["data-kd-static-root"] = "true"
    _append_no_js_fallback(soup)

    doc_script = soup.new_tag("script", id="kingdee-doc")
    doc_script["type"] = "application/json"
    doc_script.string = serialize_editor_doc_script_data(doc)
    soup.body.append(doc_script)
    return str(soup)


def _validate_dom_envelope(
    soup: BeautifulSoup,
    *,
    expected_doc: EditorDoc | None = None,
) -> None:
    contract = load_snapshot_contract()
    allowed_data_kd = frozenset(contract["dataKdAttributes"])
    ids: set[str] = set()
    for node in soup.find_all(True):
        for name in node.attrs:
            if name.lower().startswith("on"):
                raise ContractError("event attributes are forbidden")
            if name.startswith("data-kd-") and name not in allowed_data_kd:
                raise ContractError(f"unknown structured attribute: {name}")
        if node.has_attr("contenteditable"):
            raise ContractError("structured read-only DOM cannot be contenteditable")
        for attribute in _URL_ATTRIBUTES:
            if not node.has_attr(attribute):
                continue
            value = str(node.get(attribute, ""))
            if (
                not value
                or value != value.strip()
                or any(
                    ord(character) < 0x20 or ord(character) == 0x7F
                    for character in value
                )
            ):
                raise ContractError(
                    "structured URL attribute is empty or contains controls"
                )
        if node.has_attr("id"):
            value = str(node["id"])
            if value in ids:
                raise ContractError(f"duplicate DOM id: {value}")
            ids.add(value)

    selector_nodes = {
        selector: list(soup.select(selector))
        for selector in contract["reservedSelectors"]
    }
    required = {
        "script#kingdee-doc": ("kingdee-doc", "script"),
        "[data-kd-static-root]": ("kingdee-static", None),
        "[data-kd-fallback-root]": ("kingdee-fallback", "style"),
    }
    for selector, (expected_id, expected_tag) in required.items():
        nodes = selector_nodes.get(selector, [])
        if len(nodes) != 1:
            raise ContractError(
                f"structured artifact requires exactly one {selector}"
            )
        node = nodes[0]
        if str(node.get("id", "")) != expected_id:
            raise ContractError(f"reserved root id mismatch: {selector}")
        if expected_tag is not None and node.name != expected_tag:
            raise ContractError(f"reserved root tag mismatch: {selector}")
    editor_roots = selector_nodes.get("[data-kd-editor-root]", [])
    if len(editor_roots) > 1:
        raise ContractError("structured artifact has duplicate editor roots")
    if editor_roots and str(editor_roots[0].get("id", "")) != "kingdee-editor":
        raise ContractError("reserved editor root id mismatch")

    doc_script = selector_nodes["script#kingdee-doc"][0]
    if doc_script.get("type") != "application/json":
        raise ContractError("structured document script type mismatch")
    fallback = selector_nodes["[data-kd-fallback-root]"][0]
    if fallback.find_parent("noscript") is None:
        raise ContractError("structured fallback must be inside noscript")
    if expected_doc is not None:
        raw = (doc_script.string or doc_script.get_text()).encode("utf-8")
        embedded = validate_editor_doc(_decode_editor_doc_json(raw))
        if canonical_json_bytes(embedded) != canonical_json_bytes(expected_doc):
            raise ContractError("embedded EditorDoc does not match caller document")


def _surface_attribute_value(name: str, value: Any) -> Any:
    if name in {"class", "style"}:
        return "<presentation>"
    if name in _URL_ATTRIBUTES:
        return "<url-slot>"
    if isinstance(value, list):
        return list(value)
    return str(value)


def _component_surface_projection(soup: BeautifulSoup) -> list[dict[str, Any]]:
    projection: list[dict[str, Any]] = []
    for component in soup.select("[data-component-id]"):
        nodes = [component, *component.find_all(True)]
        positions = {id(node): index for index, node in enumerate(nodes)}
        records = []
        for node in nodes:
            parent = node.parent
            parent_index = (
                positions.get(id(parent))
                if isinstance(parent, Tag)
                else None
            )
            direct_text = "".join(
                str(child)
                for child in node.children
                if isinstance(child, NavigableString)
            )
            attributes = {
                name: _surface_attribute_value(name, value)
                for name, value in sorted(node.attrs.items())
            }
            records.append(
                {
                    "tag": node.name,
                    "parent": parent_index,
                    "text": _canonical_text(direct_text),
                    "attributes": attributes,
                }
            )
        projection.append(
            {
                "componentId": str(component.get("data-component-id", "")),
                "nodes": records,
            }
        )
    return projection


def _expected_component_surface(doc: EditorDoc) -> list[dict[str, Any]]:
    from .compiler import _base_static_snapshot_for_doc, _projection_html

    projected = render_structured_shell(
        _projection_html(doc),
        doc,
        snapshot=_base_static_snapshot_for_doc(doc),
    )
    return _component_surface_projection(
        BeautifulSoup(projected, "html.parser")
    )


def _assert_component_surface_matches(
    soup: BeautifulSoup,
    doc: EditorDoc,
) -> None:
    actual = _component_surface_projection(soup)
    expected = _expected_component_surface(doc)
    if canonical_json_bytes(
        {"components": actual}
    ) != canonical_json_bytes({"components": expected}):
        raise ContractError(
            "structured component render surface does not match EditorDoc"
        )


def snapshot_from_html(html_text: str) -> StaticSnapshot:
    soup = BeautifulSoup(html_text, "html.parser")
    _validate_dom_envelope(soup)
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
            node.name == "style"
            and node.get("id") == "kingdee-fallback"
            and node.has_attr("data-kd-fallback-root")
        ):
            allowed = {"id"}
        elif node.name == "style" and node.get("id") == "kingdee-structured-styles":
            allowed = {"id"}
        elif node.name == "script" and node.get("id") == "kingdee-structured-runtime":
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
                valid_cover_field = (
                    expected_cover_field in {"title", "subtitle"}
                    or (
                        path.startswith("metadata.")
                        and expected_cover_field
                        in {
                            "speaker",
                            "department",
                            "meeting_group",
                            "edition",
                            "date_location",
                            "year",
                        }
                    )
                )
                if (
                    not valid_cover_field
                    or str(cover_field) != expected_cover_field
                ):
                    raise ContractError(
                        f"visible binding cover field mismatch: {path}"
                    )
            value: Any = raw_value
            if path == "metadata.year":
                if not _STRICT_DECIMAL_YEAR.fullmatch(raw_value):
                    raise ContractError(
                        "structured metadata.year is not canonical decimal"
                    )
                value = int(raw_value)
            elif (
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
        locked = [
            {
                "key": "notes",
                "text": str(section.get("data-notes", "")),
            }
        ]
        for node in section.select('[id^="kd-locked:"]'):
            owner, key = _decode_pair_id(str(node.get("id", "")), "kd-locked")
            if owner != str(section.get("id", "")) or key == "notes":
                raise ContractError("structured locked node owner mismatch")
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
                elif str(node.get("id", "")).startswith("kd-locked:"):
                    _owner, locked_key = _decode_pair_id(
                        str(node.get("id", "")),
                        "kd-locked",
                    )
                    path = (
                        f"locked.{slide_position:02d}."
                        f"{locked_key}"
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
    return validate_static_snapshot(
        {"contractVersion": 1, "slides": slides}
    )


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


def reconcile_editor_doc_and_dom(
    doc: EditorDoc,
    html_text: str,
    policy: EditorPolicy,
) -> ValidationReport:
    try:
        validated = validate_editor_doc(doc)
        expected_policy = resolve_editor_policy(validated)
        if canonical_json_bytes(policy) != canonical_json_bytes(expected_policy):
            raise ContractError("structured policy authority mismatch")
        soup = BeautifulSoup(html_text, "html.parser")
        _validate_dom_envelope(soup, expected_doc=validated)
        snapshot = snapshot_from_html(html_text)
        assert_snapshot_matches_doc(
            html_text,
            validated,
            actual=snapshot,
        )
        _assert_component_surface_matches(soup, validated)
    except (
        ContractError,
        KeyError,
        TypeError,
        ValueError,
        OSError,
        UnicodeError,
        RecursionError,
    ) as exc:
        return ValidationReport(
            (
                Issue(
                    "integrity-error",
                    f"structured reconciliation failed: {exc}",
                ),
            )
        )
    return ValidationReport()


__all__ = [
    "assert_snapshot_matches_doc",
    "reconcile_editor_doc_and_dom",
    "render_structured_shell",
    "snapshot_from_html",
]
