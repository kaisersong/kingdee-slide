from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Mapping

from bs4 import BeautifulSoup

from kingdee_slide.brand.assets import AssetManifest, load_asset_manifest
from kingdee_slide.brand.contract import BrandContract, DEFAULT_BRAND, resolve_brand
from kingdee_slide.validation.issues import Issue, ValidationReport


EXPORT_MANIFEST = ".kingdee-slide-export.json"
EXPORT_VERSION = 2


class DirtyTargetError(RuntimeError):
    def __init__(self, message: str, report: ValidationReport) -> None:
        super().__init__(message)
        self.report = report


@dataclass(frozen=True)
class ThemeSyncResult:
    target: Path
    report: ValidationReport

    @property
    def ok(self) -> bool:
        return self.report.ok


def _root() -> Path:
    return Path(__file__).resolve().parents[1]


def _brand_assets(brand: BrandContract) -> tuple[AssetManifest, ...]:
    manifests: list[AssetManifest] = []
    if brand.id == "group-standard-2024":
        manifests.append(
            load_asset_manifest(
                _root() / "assets/brand/group-standard-2024/manifest.json"
            )
        )
    manifests.append(load_asset_manifest(_root() / "assets/brand/manifest.json"))
    return tuple(manifests)


def _asset_data_url(manifests: tuple[AssetManifest, ...], key: str) -> str:
    for manifest in manifests:
        if key in manifest.assets:
            return manifest.data_url(key)
    raise KeyError(f"unknown theme asset: {key}")


def _asset_payloads(manifests: tuple[AssetManifest, ...]) -> dict[str, bytes]:
    payloads: dict[str, bytes] = {}
    for manifest in manifests:
        report = manifest.verify_all()
        if not report.ok:
            details = ", ".join(issue.code for issue in report.issues)
            raise RuntimeError(f"canonical brand assets are invalid: {details}")
        for entry in manifest.assets.values():
            name = Path(entry.file).name
            payload = (manifest.path.parent / entry.file).read_bytes()
            existing = payloads.get(name)
            if existing is not None and existing != payload:
                raise RuntimeError(f"theme asset filename collision: {name}")
            payloads[name] = payload
    return payloads


def _font_stack(brand: BrandContract) -> str:
    return ", ".join(
        f'"{font}"' if " " in font or font == "微软雅黑" else font
        for font in brand.font_stack
    )


def _compatibility_css(brand: BrandContract) -> str:
    color_variables = "\n".join(
        f"  --kd-{token.replace('_', '-')}: {value};"
        for token, value in brand.colors.items()
    )
    type_variables = "\n".join(
        f"  --kd-type-{role}: {size}px;"
        for role, size in brand.type_roles.items()
    )
    geometry_variables = "\n".join(
        f"  --kd-geometry-{name.replace('_', '-')}: {value}px;"
        for name, value in brand.geometry.items()
    )
    gradient_variables = "\n".join(
        "  --kd-gradient-{}: linear-gradient(90deg, {});".format(
            name,
            ", ".join(f"{color} {offset * 100:g}%" for offset, color in stops),
        )
        for name, stops in brand.gradients.items()
    )
    return f"""
:root {{
  --kd-brand-contract: "{brand.id}";
{color_variables}
{type_variables}
{geometry_variables}
{gradient_variables}
  --kd-font: {_font_stack(brand)};
  --text-primary: var(--kd-text);
  --text-secondary: var(--kd-muted);
}}
* {{ box-sizing: border-box; }}
html, body {{ margin: 0; min-height: 100%; }}
body {{ font-family: {_font_stack(brand)}; color: var(--kd-text); background: var(--kd-canvas); letter-spacing: 0; }}
.slide {{ position: relative; width: 1440px; height: 900px; margin: 0 auto; overflow: hidden; background: var(--kd-white); }}
.slide + .slide {{ margin-top: 24px; }}
.slide-title {{ color: var(--kd-white); background: var(--kd-blue); }}
.kd-hero-image, .kd-section-image, .kd-toc-image, .kd-closing-image {{ position: absolute; inset: 0; width: 100%; height: 100%; object-fit: cover; }}
.kd-logo-left, .kd-logo-right, .kd-logo-right-section, .kd-logo-right-toc {{ position: absolute; z-index: 5; width: 126px; height: auto; object-fit: contain; }}
.kd-brand-motion {{ position: absolute; z-index: 4; top: 18px; left: 30px; width: 192px; height: 108px; object-fit: contain; pointer-events: none; }}
.kd-logo-left {{ top: var(--kd-geometry-logo-top); left: var(--kd-geometry-title-left); }}
.kd-logo-right, .kd-logo-right-toc {{ top: var(--kd-geometry-logo-top); right: var(--kd-geometry-logo-right); padding: 8px 12px; border-radius: 4px; background: var(--kd-blue); }}
.kd-logo-right-section {{ top: var(--kd-geometry-logo-top); right: var(--kd-geometry-logo-right); }}
.title-content {{ position: absolute; z-index: 3; left: var(--kd-geometry-title-left); right: var(--kd-geometry-content-right); top: 210px; bottom: 130px; display: flex; flex-direction: column; justify-content: center; }}
.title-main {{ max-width: 1120px; margin: 0; font-size: var(--kd-type-cover-title); line-height: 1.16; font-weight: 700; text-wrap: balance; }}
.title-sub {{ max-width: 980px; margin: 28px 0 0; font-size: var(--kd-type-subtitle); line-height: 1.5; }}
.slide-content {{ padding: var(--kd-geometry-title-top) var(--kd-geometry-content-right) var(--kd-geometry-content-bottom) var(--kd-geometry-content-left); }}
.content-header {{ position: absolute; left: var(--kd-geometry-title-left); right: 230px; top: var(--kd-geometry-title-top); }}
.content-title {{ max-width: 1080px; margin: 0; font-size: var(--kd-type-page-title); line-height: 1.25; font-weight: 700; text-wrap: balance; }}
.content-subtitle {{ margin: 14px 0 0; color: var(--kd-muted); font-size: var(--kd-type-subtitle); line-height: 1.45; }}
.content-body {{ position: absolute; left: var(--kd-geometry-content-left); right: var(--kd-geometry-content-right); top: var(--kd-geometry-content-top); bottom: var(--kd-geometry-content-bottom); padding: 34px 42px; background: var(--kd-card); font-size: var(--kd-type-body); line-height: 1.55; }}
.content-body ul {{ margin: 0; padding-left: 28px; }}
.content-body li + li {{ margin-top: 16px; }}
.cols-2 {{ display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 22px; margin-top: 24px; }}
.kd-card {{ min-height: 130px; padding: 24px 28px; border: 1px solid var(--kd-border); border-radius: 6px; background: var(--kd-white); }}
.kd-card-body {{ margin: 0; font-size: var(--kd-type-body); line-height: 1.5; }}
.slide-section {{ color: var(--kd-white); background: var(--kd-blue); }}
.section-content {{ position: absolute; z-index: 3; left: var(--kd-geometry-content-left); right: var(--kd-geometry-content-right); top: 220px; bottom: 130px; display: flex; flex-direction: column; justify-content: center; }}
.section-number {{ color: var(--kd-cyan); font-size: var(--kd-type-label); font-weight: 700; }}
.section-divider {{ width: 74px; height: 5px; margin: 22px 0; background: var(--kd-cyan); }}
.section-title {{ max-width: 1080px; margin: 0; font-size: 60px; line-height: 1.2; text-wrap: balance; }}
.slide-toc {{ padding: var(--kd-geometry-title-top) var(--kd-geometry-content-right); }}
.toc-title {{ position: relative; z-index: 2; margin: 0; font-size: var(--kd-type-page-title); }}
.toc-content {{ position: relative; z-index: 2; width: 62%; margin-top: 90px; display: grid; gap: 12px; }}
.toc-item {{ display: grid; grid-template-columns: 64px 1fr 70px; gap: 18px; align-items: center; padding: 18px 0; border-bottom: 1px solid var(--kd-border); font-size: var(--kd-type-body); }}
.toc-number, .toc-page {{ color: var(--kd-blue); font-weight: 700; }}
.slide-closing {{ color: var(--kd-white); background: var(--kd-blue); }}
.slide-closing p {{ font-size: var(--kd-type-subtitle) !important; }}
.kd-closing-image-left {{ position: absolute; z-index: 2; left: var(--kd-geometry-content-left); top: 180px; max-width: 440px; max-height: 440px; object-fit: contain; }}
.kd-copyright-gray, .kd-confidential-gray {{ position: absolute; z-index: 4; bottom: var(--kd-geometry-footer-bottom); color: rgba(255,255,255,.82); font-size: var(--kd-type-footer); }}
.kd-copyright-gray {{ left: var(--kd-geometry-content-left); }}
.kd-confidential-gray {{ right: var(--kd-geometry-content-right); }}
.kd-reveal {{ opacity: 1; transform: none; }}
""".strip()


def _reference_markdown(brand: BrandContract) -> str:
    css = _compatibility_css(brand)
    body_min = brand.type_roles["body"]
    return f"""# Kingdee Standard Theme

Generated from `kingdee-slide` brand contract `{brand.id}`. Do not edit this compatibility copy by hand.

## Scope

Use this theme for standard Kingdee business presentations. The cover contains only title, subtitle, presenter, department, date, location, confidentiality, logo, and brand background. Never put KPI, cards, charts, tables, process diagrams, or body content on the cover.

Body text stays at or above {body_min}px for this profile. Use a wider layout or split the page before reducing type. Titles use at most two balanced lines. Microsoft YaHei is always the first font.

## Brand CSS

```css
{css}
```

## Signature Elements

- Required classes: `.slide-title`, `.slide-toc`, `.slide-section`, `.slide-content`, `.slide-closing`, `.kd-logo-left`, `.kd-logo-right`, `.content-header`, `.content-body`.
- Use canonical layout roles: `title`, `toc`, `section`, `content`, `cta_close`.
- Assets come from the generated `assets/` directory or the embedded data URLs in `starter.html`.

## Canonical Export Contract

- Keep `Microsoft YaHei` first in every font stack.
- Keep the cover identity-only and free of content components.
- Keep body text at {body_min}px or larger and split before shrinking.
- Preserve title balance, role structure, and canonical Kingdee color tokens.
- Do not introduce external image, font, script, or stylesheet dependencies.

## Style Preview Checklist

- Cover uses the standard Kingdee background and no KPI.
- Agenda, section, content, and closing roles remain visually distinct.
- Content uses the available area without empty cards or decorative filler.
- Long titles remain within two balanced lines.
"""


def _starter_html(
    brand: BrandContract, assets: tuple[AssetManifest, ...]
) -> str:
    def data(key: str) -> str:
        return _asset_data_url(assets, key)

    css = _compatibility_css(brand)
    cover = brand.assets["cover"]
    agenda = brand.assets["agenda"]
    section = brand.assets["section"]
    closing = brand.assets["closing"]
    thanks = brand.assets["thanks"]
    logo_light = brand.assets["logo-light"]
    logo_dark = brand.assets["logo-dark"]
    motion = brand.assets["motion"]
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Kingdee Standard Theme</title>
<style>
{css}
.asset-seeds {{ display: none; }}
</style>
</head>
<body data-preset="Kingdee" data-brand-contract="{brand.id}">
<div class="asset-seeds" aria-hidden="true">
  <img class="kd-logo-default" src="{data(logo_dark)}" alt="">
  <img class="kd-logo-white" src="{data(logo_dark)}" alt="">
  <img class="kd-brand-light" src="{data(logo_light)}" alt="">
  <img class="kd-hero-image" src="{data(cover)}" alt="">
  <img class="kd-section-image" src="{data(section)}" alt="">
  <img class="kd-toc-image" src="{data(agenda)}" alt="">
  <img class="kd-closing-image-left" src="{data(thanks)}" alt="">
  <img class="kd-closing-image" src="{data(closing)}" alt="">
</div>
<section class="slide slide-title" data-surface="dark">
  <img class="kd-hero-image" src="{data(cover)}" alt="">
  <img class="kd-brand-motion" src="{data(motion)}" alt="">
  <div class="title-content">
    <h1 class="title-main kd-reveal" data-type-role="cover-title">金蝶标准演示文稿</h1>
    <p class="title-sub kd-reveal" data-type-role="subtitle">标准品牌兼容主题</p>
  </div>
</section>
</body>
</html>
"""


def _sha256(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _json_bytes(payload: Mapping[str, object]) -> bytes:
    return (json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode(
        "utf-8"
    )


def _build_export(brand_profile: str | None = None) -> dict[str, bytes]:
    brand = resolve_brand(brand_profile)
    assets = _brand_assets(brand)
    files: dict[str, bytes] = {
        "reference.md": _reference_markdown(brand).encode("utf-8"),
        "starter.html": _starter_html(brand, assets).encode("utf-8"),
    }
    for name, payload in _asset_payloads(assets).items():
        files[f"assets/{name}"] = payload
    entries = [
        {"path": path, "sha256": _sha256(payload), "size": len(payload)}
        for path, payload in sorted(files.items())
    ]
    files[EXPORT_MANIFEST] = _json_bytes(
        {
            "version": EXPORT_VERSION,
            "generator": "kingdee-slide",
            "brand_contract": brand.id,
            "type_roles": dict(brand.type_roles),
            "geometry": dict(brand.geometry),
            "files": entries,
        }
    )
    return files


def _safe_relative(path: str) -> Path:
    pure = PurePosixPath(path)
    if pure.is_absolute() or ".." in pure.parts:
        raise ValueError(f"unsafe export path: {path}")
    return Path(*pure.parts)


def _actual_files(target: Path) -> set[str]:
    return {
        path.relative_to(target).as_posix()
        for path in target.rglob("*")
        if path.is_file()
    }


def check_theme(
    target: str | Path, *, brand_profile: str | None = None
) -> ValidationReport:
    destination = Path(target)
    desired = _build_export(brand_profile)
    if not destination.is_dir():
        return ValidationReport(
            (Issue("target_missing", f"theme target is missing: {destination}"),)
        )
    issues: list[Issue] = []
    actual = _actual_files(destination)
    expected = set(desired)
    for path in sorted(expected - actual):
        issues.append(Issue("missing_file", f"missing generated theme file: {path}"))
    for path in sorted(actual - expected):
        issues.append(
            Issue("unexpected_extra_file", f"unexpected theme file: {path}")
        )
    for path in sorted(actual & expected):
        if (destination / _safe_relative(path)).read_bytes() != desired[path]:
            issues.append(Issue("content_drift", f"generated theme file drifted: {path}"))
    return ValidationReport(tuple(issues))


def _declared_clean_report(target: Path) -> ValidationReport:
    manifest_path = target / EXPORT_MANIFEST
    if not manifest_path.is_file():
        return ValidationReport(
            (Issue("export_manifest_missing", f"existing target has no {EXPORT_MANIFEST}"),)
        )
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        entries = manifest["files"]
    except (OSError, KeyError, TypeError, json.JSONDecodeError) as exc:
        return ValidationReport(
            (Issue("export_manifest_invalid", f"cannot read existing export manifest: {exc}"),)
        )
    issues: list[Issue] = []
    declared: set[str] = {EXPORT_MANIFEST}
    for value in entries:
        try:
            relative = str(value["path"])
            expected_hash = str(value["sha256"])
            path = target / _safe_relative(relative)
        except (KeyError, TypeError, ValueError) as exc:
            issues.append(Issue("export_manifest_invalid", f"invalid manifest entry: {exc}"))
            continue
        declared.add(relative)
        if not path.is_file():
            issues.append(Issue("declared_file_missing", f"declared file is missing: {relative}"))
        elif _sha256(path.read_bytes()) != expected_hash:
            issues.append(Issue("declared_file_dirty", f"declared file changed: {relative}"))
    for relative in sorted(_actual_files(target) - declared):
        issues.append(Issue("unexpected_extra_file", f"unexpected theme file: {relative}"))
    return ValidationReport(tuple(issues))


def _write_export_tree(target: Path, files: Mapping[str, bytes]) -> None:
    for relative, payload in sorted(files.items()):
        path = target / _safe_relative(relative)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload)


def sync_theme(
    target: str | Path, *, brand_profile: str | None = None
) -> ThemeSyncResult:
    destination = Path(target).resolve()
    if destination.exists() and not destination.is_dir():
        report = ValidationReport(
            (Issue("target_not_directory", f"theme target is not a directory: {destination}"),)
        )
        raise DirtyTargetError("dirty target is not a directory", report)
    if destination.exists():
        clean_report = _declared_clean_report(destination)
        if not clean_report.ok:
            message = "dirty target cannot be synchronized"
            if "export_manifest_missing" in clean_report.codes:
                message = "dirty target has no export manifest"
            raise DirtyTargetError(message, clean_report)

    files = _build_export(brand_profile)
    destination.parent.mkdir(parents=True, exist_ok=True)
    staged = Path(
        tempfile.mkdtemp(prefix=f".{destination.name}.staged-", dir=destination.parent)
    )
    retired: Path | None = None
    try:
        _write_export_tree(staged, files)
        if destination.exists():
            retired = destination.parent / f".{destination.name}.retired-{uuid.uuid4().hex}"
            os.replace(destination, retired)
            try:
                os.replace(staged, destination)
            except Exception:
                os.replace(retired, destination)
                retired = None
                raise
        else:
            os.replace(staged, destination)
        report = check_theme(destination, brand_profile=brand_profile)
        if not report.ok:
            if retired is not None and retired.exists():
                shutil.rmtree(destination)
                os.replace(retired, destination)
                retired = None
            raise RuntimeError("synchronized theme failed deterministic check")
        return ThemeSyncResult(destination, report)
    finally:
        if staged.exists():
            shutil.rmtree(staged)
        if retired is not None and retired.exists():
            shutil.rmtree(retired)


def compare_exported_theme_contract(
    html_text: str,
    brand: BrandContract = DEFAULT_BRAND,
) -> ValidationReport:
    soup = BeautifulSoup(html_text, "html.parser")
    issues: list[Issue] = []
    body = soup.body
    if body is None or str(body.get("data-preset", "")) != "Kingdee":
        issues.append(Issue("preset_identity", "rendered compatibility theme is not Kingdee"))
    css = "\n".join(style.get_text() for style in soup.find_all("style"))

    def css_value(name: str) -> str:
        match = re.search(
            rf"{re.escape(name)}\s*:\s*([^;]+)", css, re.IGNORECASE
        )
        return match.group(1).strip().strip("'\"") if match else ""

    body_brand = str(body.get("data-brand-contract", "")) if body else ""
    css_brand = css_value("--kd-brand-contract")
    declared_brands = tuple(value for value in (body_brand, css_brand) if value)
    if not declared_brands or any(value != brand.id for value in declared_brands):
        issues.append(
            Issue(
                "brand_contract_mismatch",
                f"expected brand contract {brand.id}, found "
                f"{', '.join(declared_brands) or 'missing'}",
            )
        )
    font_match = re.search(r"font-family\s*:\s*([^;}]+)", css, re.IGNORECASE)
    first_font = (
        font_match.group(1).split(",", 1)[0].strip().strip("'\"") if font_match else ""
    )
    if first_font != brand.font_stack[0]:
        issues.append(Issue("font_stack_order", "Microsoft YaHei is not the first font"))
    for token, value in brand.colors.items():
        css_name = f"--kd-{token.replace('_', '-')}"
        if css_value(css_name).upper() != value.upper():
            issues.append(Issue("brand_token_mismatch", f"missing canonical token {css_name}"))
    for role, size in brand.type_roles.items():
        css_name = f"--kd-type-{role}"
        if css_value(css_name).lower() != f"{size}px":
            issues.append(
                Issue("type_role_mismatch", f"missing canonical type role {css_name}")
            )
    for name, value in brand.geometry.items():
        css_name = f"--kd-geometry-{name.replace('_', '-')}"
        if css_value(css_name).lower() != f"{value}px":
            issues.append(
                Issue("geometry_mismatch", f"missing canonical geometry {css_name}")
            )
    if not soup.select("section.slide"):
        issues.append(Issue("slide_structure_missing", "rendered theme has no slide sections"))
    cover = soup.select_one("section.slide-title")
    if cover is None:
        issues.append(Issue("cover_structure_missing", "rendered theme has no title slide"))
    elif cover.select(".metric, .kd-card, table, chart, [data-component-role]"):
        issues.append(Issue("cover_content_component", "title slide contains content components"))
    for image in soup.select("img[src]"):
        if not str(image.get("src", "")).startswith("data:image/"):
            issues.append(Issue("external_asset", "compatibility theme uses an external image"))
    if "meeting-cover" in html_text or "meeting-report" in html_text:
        issues.append(Issue("scenario_scope_leak", "scenario-specific content leaked into theme"))
    return ValidationReport(tuple(issues))


__all__ = [
    "DirtyTargetError",
    "ThemeSyncResult",
    "check_theme",
    "compare_exported_theme_contract",
    "sync_theme",
]
