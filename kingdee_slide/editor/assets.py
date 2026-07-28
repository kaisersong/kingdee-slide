from __future__ import annotations

import base64
import binascii
import hashlib
import re
from collections import Counter
from collections.abc import Mapping
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import unquote_to_bytes

from bs4 import BeautifulSoup, Tag

from kingdee_slide.errors import ContractError
from kingdee_slide.media import (
    ROLE_DIRECTORIES,
    load_canonical_media_manifest,
    parse_manifest_reference,
    parse_media_reference,
)
from kingdee_slide.renderer.html import _catalog
from kingdee_slide.renderer.layouts import RENDERERS
from kingdee_slide.validation.issues import Issue, ValidationReport

from .compiler import (
    _base_static_snapshot_for_doc,
    editor_doc_to_deck,
)
from .reconcile import render_structured_shell
from .schema import validate_editor_doc
from .types import EditorDoc


_CSS_URL_RE = re.compile(r"url\(\s*(['\"]?)(.*?)\1\s*\)", re.IGNORECASE)
_CSS_IMPORT_RE = re.compile(
    r"@import\s+(?:url\()?\s*(?:(['\"])(.*?)\1|([^'\")\s;]+))",
    re.IGNORECASE,
)


def _css_import_targets(text: str) -> list[str]:
    targets: list[str] = []
    for match in _CSS_IMPORT_RE.finditer(text):
        quote, quoted, unquoted = match.group(1), match.group(2), match.group(3)
        targets.append(quoted if quote is not None else unquoted)
    return targets


_URL_ATTRIBUTES = (
    ("img[src]", "src"),
    ("img[srcset]", "srcset"),
    ("video[src]", "src"),
    ("video[poster]", "poster"),
    ("source[src]", "src"),
    ("source[srcset]", "srcset"),
    ("track[src]", "src"),
    ("audio[src]", "src"),
    ("iframe[src]", "src"),
    ("embed[src]", "src"),
    ("object[data]", "data"),
    ("base[href]", "href"),
    ("svg image[href]", "href"),
    ("svg image[xlink\\:href]", "xlink:href"),
    ("svg use[href]", "href"),
    ("svg use[xlink\\:href]", "xlink:href"),
)


def _expected_structured_html(doc: EditorDoc) -> str:
    deck = editor_doc_to_deck(doc)
    brand = __import__(
        "kingdee_slide.brand.contract",
        fromlist=["resolve_brand"],
    ).resolve_brand(doc["brandProfile"])
    catalog = _catalog(deck.scenario, brand)
    total = len(deck.slides)
    slides = "".join(
        RENDERERS[slide.role](
            slide,
            deck,
            catalog,
            brand,
            index,
            total,
        )
        for index, slide in enumerate(deck.slides, start=1)
    )
    legacy = (
        '<!doctype html><html><body><main class="deck-viewport" '
        'aria-label="Kingdee presentation"><div class="deck-stage">'
        f"{slides}</div></main></body></html>"
    )
    return render_structured_shell(
        legacy,
        doc,
        snapshot=_base_static_snapshot_for_doc(doc),
    )


def _node_path(node: Tag) -> tuple[int, ...]:
    path: list[int] = []
    current: Tag | None = node
    while current is not None and current.name != "[document]":
        if current.has_attr("data-kd-static-root"):
            path.append(-1)
            break
        parent = current.parent
        if not isinstance(parent, Tag):
            break
        siblings = [child for child in parent.children if isinstance(child, Tag)]
        path.append(siblings.index(current))
        current = parent
    return tuple(reversed(path))


def _url_slots(html_text: str) -> list[tuple[tuple[int, ...], str, int, str]]:
    soup = BeautifulSoup(html_text, "html.parser")
    slots: list[tuple[tuple[int, ...], str, int, str]] = []
    for selector, attribute in _URL_ATTRIBUTES:
        for node in soup.select(selector):
            value = str(node.get(attribute, ""))
            _assert_url_literal(value)
            slots.append((_node_path(node), attribute, 0, value))
    for node in soup.select("[style]"):
        style = str(node.get("style", ""))
        values = [
            match.group(2) for match in _CSS_URL_RE.finditer(style)
        ] + _css_import_targets(style)
        for value in values:
            _assert_url_literal(value)
        slots.extend(
            (_node_path(node), "style-url", index, value)
            for index, value in enumerate(values)
        )
    for node in soup.find_all("style"):
        text = node.string or node.get_text()
        values = [
            match.group(2) for match in _CSS_URL_RE.finditer(text)
        ] + _css_import_targets(text)
        for value in values:
            _assert_url_literal(value)
        slots.extend(
            (_node_path(node), "style-text-url", index, value)
            for index, value in enumerate(values)
        )
    return sorted(slots)


def _assert_url_literal(value: str) -> None:
    if (
        not value
        or value != value.strip()
        or any(ord(character) < 0x20 or ord(character) == 0x7F for character in value)
    ):
        raise ContractError("URL surface value is empty or contains controls")


def _decode_data_url(value: str) -> bytes:
    try:
        header, payload = value.split(",", 1)
        if ";base64" in header.lower():
            return base64.b64decode(payload, validate=True)
        return unquote_to_bytes(payload)
    except (ValueError, binascii.Error) as exc:
        raise ContractError("invalid inline asset data URL") from exc


def _asset_slots(
    soup: BeautifulSoup,
    doc: EditorDoc,
) -> list[tuple[str, str, str]]:
    result: list[tuple[str, str, str]] = []
    for slide in doc["slides"]:
        for component in slide["components"]:
            roots = soup.select(
                f'[data-component-id="{component["id"]}"]'
            )
            if len(roots) != 1:
                raise ContractError("asset component root is not unique")
            root = roots[0]
            data = component["data"]
            if component["type"] == "image" and "assetId" in data:
                nodes = root.select("img[src][data-kd-asset-id]")
                if len(nodes) != 1:
                    raise ContractError("image asset slot is not unique")
                result.append(
                    (
                        str(data["assetId"]),
                        "image",
                        str(nodes[0].get("src", "")),
                    )
                )
            if component["type"] == "video":
                if "assetId" in data:
                    nodes = root.select(
                        "video > source[src][data-kd-asset-id]"
                    )
                    if len(nodes) != 1:
                        raise ContractError("video asset slot is not unique")
                    result.append(
                        (
                            str(data["assetId"]),
                            "video",
                            str(nodes[0].get("src", "")),
                        )
                    )
                if "posterAssetId" in data:
                    nodes = root.select(
                        "video[poster][data-kd-asset-id]"
                    )
                    if len(nodes) != 1:
                        raise ContractError("poster asset slot is not unique")
                    result.append(
                        (
                            str(data["posterAssetId"]),
                            "poster",
                            str(nodes[0].get("poster", "")),
                        )
                    )
                if "captionsAssetId" in data:
                    nodes = root.select(
                        "video > track[src][data-kd-asset-id]"
                    )
                    if len(nodes) != 1:
                        raise ContractError("captions asset slot is not unique")
                    result.append(
                        (
                            str(data["captionsAssetId"]),
                            "captions",
                            str(nodes[0].get("src", "")),
                        )
                    )
    actual_markers = [
        str(node.get("data-kd-asset-id", ""))
        for node in soup.select("[data-kd-asset-id]")
    ]
    if Counter(actual_markers) != Counter(asset_id for asset_id, _, _ in result):
        raise ContractError("DOM asset marker multiplicity mismatch")
    return result


def _assert_inline_assets(assets: list[Mapping[str, Any]]) -> None:
    for asset in assets:
        if asset["sidecar"]:
            continue
        if (
            asset["bundleId"] is not None
            or asset["manifestRef"] is not None
            or not str(asset["url"]).startswith("data:")
        ):
            raise ContractError("inline AssetRecord authority mismatch")
        payload = _decode_data_url(str(asset["url"]))
        digest = "sha256:" + hashlib.sha256(payload).hexdigest()
        if (
            asset["contentHash"] != digest
            or asset["sizeBytes"] != len(payload)
        ):
            raise ContractError("inline AssetRecord content mismatch")


def _safe_package_path(root: Path, relative: PurePosixPath) -> Path:
    if relative.is_absolute() or ".." in relative.parts or "." in relative.parts:
        raise ContractError("sidecar path escapes package root")
    current = root
    for part in relative.parts:
        current = current / part
        if current.is_symlink():
            raise ContractError("sidecar symlink is forbidden")
    try:
        current.resolve(strict=False).relative_to(root.resolve(strict=True))
    except (OSError, ValueError) as exc:
        raise ContractError("sidecar path escapes package root") from exc
    return current


def _assert_sidecar_assets(
    assets: list[Mapping[str, Any]],
    package_root: Path | None,
) -> None:
    sidecars = [asset for asset in assets if asset["sidecar"]]
    if not sidecars:
        return
    if package_root is None or not package_root.is_dir():
        raise ContractError("sidecar assets require explicit package_root")
    manifests = {str(asset["manifestRef"]) for asset in sidecars}
    bundles = {str(asset["bundleId"]) for asset in sidecars}
    if len(manifests) != 1 or len(bundles) != 1:
        raise ContractError("sidecar authority is ambiguous")
    manifest_ref = next(iter(manifests))
    sidecar_name, bundle_id = parse_manifest_reference(manifest_ref)
    if bundle_id != next(iter(bundles)):
        raise ContractError("sidecar bundle authority mismatch")
    manifest_path = _safe_package_path(
        package_root,
        PurePosixPath(sidecar_name) / bundle_id / "media-manifest.json",
    )
    if not manifest_path.is_file():
        raise ContractError("sidecar manifest is missing")
    manifest = load_canonical_media_manifest(
        manifest_path,
        sidecar_name=sidecar_name,
    )
    if manifest["bundle_id"] != bundle_id:
        raise ContractError("sidecar manifest root mismatch")
    raw_assets = manifest["assets"]
    if not isinstance(raw_assets, list):
        raise ContractError("sidecar manifest assets must be an array")
    manifest_entries: dict[str, Mapping[str, Any]] = {}
    for entry in raw_assets:
        if not isinstance(entry, Mapping) or set(entry) != {
            "role",
            "path",
            "mime_type",
            "byte_size",
            "sha256",
            "source_name",
        }:
            raise ContractError("sidecar manifest entry must be closed")
        path = str(entry["path"])
        if path in manifest_entries:
            raise ContractError("duplicate sidecar manifest path")
        manifest_entries[path] = entry

    referenced_paths: set[str] = set()
    for asset in sidecars:
        reference = parse_media_reference(str(asset["url"]))
        if (
            reference.sidecar_name != sidecar_name
            or reference.bundle_id != bundle_id
        ):
            raise ContractError("sidecar URL leaves manifest bundle")
        role = {
            "image": "image",
            "video": "video",
            "poster": "poster",
        }.get(str(asset["kind"]))
        if role is None or ROLE_DIRECTORIES[role] != reference.directory:
            raise ContractError("sidecar AssetRecord kind mismatch")
        path = reference.bundle_relative_path
        entry = manifest_entries.get(path)
        if entry is None:
            raise ContractError("sidecar asset is missing from manifest")
        referenced_paths.add(path)
        file_path = _safe_package_path(
            package_root,
            PurePosixPath(sidecar_name) / bundle_id / path,
        )
        if not file_path.is_file():
            raise ContractError("sidecar asset file is missing")
        payload = file_path.read_bytes()
        digest = hashlib.sha256(payload).hexdigest()
        if (
            entry["role"] != role
            or entry["sha256"] != digest
            or entry["byte_size"] != len(payload)
            or asset["contentHash"] != f"sha256:{digest}"
            or asset["sizeBytes"] != len(payload)
        ):
            raise ContractError("sidecar asset content mismatch")
    if referenced_paths != set(manifest_entries):
        raise ContractError("sidecar manifest/EditorDoc asset set mismatch")


def reconcile_assets(
    doc: EditorDoc,
    html_text: str,
    *,
    package_root: Path | None,
) -> ValidationReport:
    try:
        validated = validate_editor_doc(doc)
        soup = BeautifulSoup(html_text, "html.parser")
        assets = list(validated["assets"])
        asset_by_id = {str(asset["id"]): asset for asset in assets}
        slots = _asset_slots(soup, validated)
        for asset_id, kind, url in slots:
            asset = asset_by_id.get(asset_id)
            if (
                asset is None
                or asset["kind"] != kind
                or asset["url"] != url
            ):
                raise ContractError("DOM asset slot does not match AssetRecord")
        referenced = {asset_id for asset_id, _, _ in slots}
        if referenced != set(asset_by_id):
            raise ContractError("AssetRecord/component reference set mismatch")
        expected_slots = _url_slots(_expected_structured_html(validated))
        actual_slots = _url_slots(html_text)
        if expected_slots != actual_slots:
            raise ContractError("renderer-owned URL slot projection mismatch")
        _assert_inline_assets(assets)
        _assert_sidecar_assets(assets, package_root)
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
                    f"structured asset reconciliation failed: {exc}",
                ),
            )
        )
    return ValidationReport()


__all__ = ["reconcile_assets"]
