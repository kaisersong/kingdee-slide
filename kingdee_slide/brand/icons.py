from __future__ import annotations

import base64
import hashlib
import json
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path, PurePosixPath
from typing import Any, Mapping

from .assets import AssetIssue, AssetValidationReport


EXTERNAL_URL_RE = re.compile(
    r"(?:https?|ftp|sftp|ws|wss|file|javascript|vbscript|data|blob):|//",
    re.IGNORECASE,
)
CSS_URL_RE = re.compile(r"url\(\s*(['\"]?)(.*?)\1\s*\)", re.IGNORECASE)
REFERENCE_ATTRIBUTES = frozenset({"href", "src"})


def _contains_external_reference(value: object, attribute: str = "") -> bool:
    text = str(value).strip()
    if not text:
        return False
    if attribute in REFERENCE_ATTRIBUTES and not text.startswith("#"):
        return True
    if EXTERNAL_URL_RE.search(text) or "@import" in text.lower():
        return True
    return any(
        target.strip() and not target.strip().startswith("#")
        for _, target in CSS_URL_RE.findall(text)
    )


@dataclass(frozen=True)
class IconFile:
    file: str
    sha256: str


@dataclass(frozen=True)
class IconVariant:
    source_slide: int
    files: Mapping[str, IconFile]


@dataclass(frozen=True)
class IconEntry:
    id: str
    name_zh: str
    aliases: tuple[str, ...]
    category: str
    variants: Mapping[str, IconVariant]
    license: str
    distribution_scope: str
    provenance_certainty: str
    source_document: str
    source_evidence: str
    root: Path

    def resolve(self, variant: str, file_type: str) -> Path:
        try:
            relative = self.variants[variant].files[file_type].file
        except KeyError as exc:
            raise KeyError(f"unknown icon variant: {self.id}/{variant}/{file_type}") from exc
        return self.root / relative

    def data_url(self, variant: str, file_type: str) -> str:
        mime = {
            "svg": "image/svg+xml",
            "png": "image/png",
        }.get(file_type)
        if mime is None:
            raise ValueError(f"unsupported icon file type: {file_type}")
        payload = base64.b64encode(self.resolve(variant, file_type).read_bytes()).decode(
            "ascii"
        )
        return f"data:{mime};base64,{payload}"


class IconCatalog:
    def __init__(self, path: Path, icons: Mapping[str, IconEntry]) -> None:
        self.path = path
        self.icons = dict(icons)

    @property
    def files(self) -> tuple[Path, ...]:
        return tuple(
            sorted(
                (
                    entry.resolve(variant, file_type)
                    for entry in self.icons.values()
                    for variant in entry.variants
                    for file_type in entry.variants[variant].files
                ),
                key=lambda path: path.as_posix(),
            )
        )

    def resolve(self, icon_id: str) -> IconEntry:
        try:
            return self.icons[icon_id]
        except KeyError as exc:
            raise KeyError(f"unknown icon: {icon_id}") from exc

    def verify_all(self) -> AssetValidationReport:
        issues: list[AssetIssue] = []
        for icon_id, entry in sorted(self.icons.items()):
            for variant, variant_entry in sorted(entry.variants.items()):
                for file_type, file_entry in sorted(variant_entry.files.items()):
                    path = entry.resolve(variant, file_type)
                    asset = f"{icon_id}/{variant}/{file_type}"
                    if not path.is_file():
                        issues.append(
                            AssetIssue("asset_missing", f"missing icon file: {path.name}", asset)
                        )
                        continue
                    digest = hashlib.sha256(path.read_bytes()).hexdigest()
                    if digest != file_entry.sha256:
                        issues.append(
                            AssetIssue(
                                "asset_digest_mismatch",
                                f"digest mismatch: {path.name}",
                                asset,
                            )
                        )
                    if file_type == "svg":
                        report = validate_svg_bytes(path.read_bytes())
                        issues.extend(
                            AssetIssue(issue.code, issue.message, asset)
                            for issue in report.issues
                        )
        return AssetValidationReport(tuple(issues))

    def validate_distribution(self, target: str) -> AssetValidationReport:
        if target != "public":
            return AssetValidationReport()
        return AssetValidationReport(
            tuple(
                AssetIssue(
                    "asset_not_publicly_distributable",
                    f"{icon_id} is {entry.distribution_scope} with license {entry.license}",
                    icon_id,
                )
                for icon_id, entry in sorted(self.icons.items())
                if entry.distribution_scope != "public" or entry.license == "unknown"
            )
        )


def validate_svg_bytes(payload: bytes) -> AssetValidationReport:
    issues: list[AssetIssue] = []
    lowered = payload.lower()
    if b"<!doctype" in lowered or b"<!entity" in lowered:
        issues.append(AssetIssue("svg_doctype", "SVG cannot declare a doctype or entity"))
    try:
        root = ET.fromstring(payload)
    except ET.ParseError as exc:
        return AssetValidationReport(
            tuple((*issues, AssetIssue("svg_invalid", f"invalid SVG XML: {exc}")))
        )
    for element in root.iter():
        local_name = element.tag.rsplit("}", 1)[-1].lower()
        if local_name == "script":
            issues.append(AssetIssue("svg_script", "SVG contains script"))
        text = element.text or ""
        if local_name == "style" and "@font-face" in text.lower():
            issues.append(AssetIssue("svg_external_font", "SVG contains a font-face rule"))
        if _contains_external_reference(text):
            issues.append(AssetIssue("svg_external_url", "SVG contains an external URL"))
        for attribute, value in element.attrib.items():
            local_attribute = attribute.rsplit("}", 1)[-1].lower()
            if local_attribute.startswith("on"):
                issues.append(
                    AssetIssue("svg_event_handler", "SVG contains an event handler")
                )
            if _contains_external_reference(value, local_attribute):
                issues.append(AssetIssue("svg_external_url", "SVG contains an external URL"))
            if local_attribute in {"font-family", "font"} and "url(" in str(value).lower():
                issues.append(
                    AssetIssue("svg_external_font", "SVG contains an external font")
                )
    unique: dict[tuple[str, str], AssetIssue] = {}
    for issue in issues:
        unique[(issue.code, issue.message)] = issue
    return AssetValidationReport(tuple(unique.values()))


def _safe_icon_file(value: Any, icon_id: str) -> IconFile:
    if not isinstance(value, Mapping):
        raise ValueError(f"invalid icon file entry: {icon_id}")
    relative = PurePosixPath(str(value.get("file", "")))
    if relative.is_absolute() or ".." in relative.parts:
        raise ValueError(f"unsafe icon path: {relative}")
    digest = str(value.get("sha256", "")).lower()
    if len(digest) != 64 or any(char not in "0123456789abcdef" for char in digest):
        raise ValueError(f"invalid icon sha256: {icon_id}")
    return IconFile(relative.as_posix(), digest)


def load_icon_catalog(path: str | Path) -> IconCatalog:
    manifest_path = Path(path).resolve()
    payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    source_document = str(payload.get("source_document", ""))
    icons: dict[str, IconEntry] = {}
    for raw in payload.get("icons", []):
        icon_id = str(raw["id"])
        if icon_id in icons:
            raise ValueError(f"duplicate icon id: {icon_id}")
        variants: dict[str, IconVariant] = {}
        for variant in ("light", "dark"):
            raw_variant = raw["variants"][variant]
            files = {
                file_type: _safe_icon_file(raw_variant["files"][file_type], icon_id)
                for file_type in ("svg", "png")
            }
            variants[variant] = IconVariant(
                int(raw_variant["source_slide"]),
                files,
            )
        icons[icon_id] = IconEntry(
            id=icon_id,
            name_zh=str(raw["name_zh"]),
            aliases=tuple(str(alias) for alias in raw.get("aliases", [])),
            category=str(raw["category"]),
            variants=variants,
            license=str(raw["license"]),
            distribution_scope=str(raw["distribution_scope"]),
            provenance_certainty=str(raw["provenance_certainty"]),
            source_document=source_document,
            source_evidence=str(raw["source_evidence"]),
            root=manifest_path.parent,
        )
    if not icons:
        raise ValueError("icon manifest is empty")
    return IconCatalog(manifest_path, icons)


def _default_manifest() -> Path:
    return (
        Path(__file__).resolve().parents[2]
        / "assets/brand/group-standard-2024/icon-manifest.json"
    )


@lru_cache(maxsize=1)
def default_icon_catalog() -> IconCatalog:
    return load_icon_catalog(_default_manifest())


def icon_exists(icon_id: str) -> bool:
    return icon_id in default_icon_catalog().icons


__all__ = [
    "IconCatalog",
    "IconEntry",
    "IconFile",
    "IconVariant",
    "default_icon_catalog",
    "icon_exists",
    "load_icon_catalog",
    "validate_svg_bytes",
]
