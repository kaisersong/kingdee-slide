from __future__ import annotations

import base64
import hashlib
import html
from pathlib import Path

from kingdee_slide.brand.assets import AssetManifest, AssetManifestError, load_asset_manifest
from kingdee_slide.brand.classification import normalize_classification
from kingdee_slide.brand.contract import BrandContract, resolve_brand
from kingdee_slide.brand.icons import IconCatalog, load_icon_catalog
from kingdee_slide.scenarios.standard.policy import SOURCE_ISSUE_CODES
from kingdee_slide.validation.ir import ValidatedDeck
from kingdee_slide.validation.structure import deck_structure, structure_sha256

from .layouts import RENDERERS
from .runtime import RUNTIME_JS
from .styles import render_styles


_STRUCTURED_RUNTIME_JS = (
    Path(__file__).resolve().parent.parent / "editor" / "runtime.js"
).read_text(encoding="utf-8")
_STRUCTURED_RUNTIME_CSS = (
    Path(__file__).resolve().parent.parent / "editor" / "styles.css"
).read_text(encoding="utf-8")
_STRUCTURED_RUNTIME_JS_SHA256_B64 = base64.b64encode(
    hashlib.sha256(_STRUCTURED_RUNTIME_JS.encode("utf-8")).digest()
).decode("ascii")
_STRUCTURED_CSP = (
    "default-src 'none'; "
    f"script-src 'sha256-{_STRUCTURED_RUNTIME_JS_SHA256_B64}'; "
    "style-src 'unsafe-inline'; "
    "img-src 'self' data: blob:; "
    "media-src 'self' data: blob:; "
    "font-src 'self' data:; "
    "connect-src 'none'; "
    "object-src 'none'; "
    "base-uri 'none'; "
    "form-action 'none'"
)


LEGACY_SOURCE_ELIGIBILITY_ISSUE_CODES = SOURCE_ISSUE_CODES | frozenset(
    {
        "meeting_source_trace_type",
        "meeting_source_trace_missing",
        "meeting_source_trace_entry",
        "meeting_source_trace_duplicate",
        "meeting_source_trace_invalid",
        "meeting_source_trace_uncovered",
        "source_trace_missing",
        "source_missing",
        "source_unverified",
    }
)


class AssetCatalog:
    def __init__(
        self,
        manifests: tuple[AssetManifest, ...],
        icons: IconCatalog | None = None,
    ) -> None:
        self.manifests = manifests
        self.icons = icons

    def data_url(self, key: str) -> str:
        for manifest in self.manifests:
            if key in manifest.assets:
                return manifest.data_url(key)
        raise KeyError(f"unknown render asset: {key}")

    def icon_urls(self, icon_id: str, variant: str) -> tuple[str, str]:
        if self.icons is None:
            raise KeyError("icon catalog is unavailable for this brand profile")
        icon = self.icons.resolve(icon_id)
        return icon.data_url(variant, "svg"), icon.data_url(variant, "png")


def _catalog(scenario: str, brand: BrandContract) -> AssetCatalog:
    root = Path(__file__).resolve().parents[2]
    manifests: list[AssetManifest] = []
    scenario_manifest = None
    if scenario == "meeting-report":
        scenario_manifest = load_asset_manifest(
            root / "assets/scenarios/meeting-report/2026-midyear/manifest.json"
        )
        manifests.append(scenario_manifest)
    icons = None
    if brand.id == "group-standard-2024":
        group_root = root / "assets/brand/group-standard-2024"
        manifests.append(load_asset_manifest(group_root / "manifest.json"))
        icons = load_icon_catalog(group_root / "icon-manifest.json")
    manifests.append(load_asset_manifest(root / "assets/brand/manifest.json"))
    for manifest in manifests:
        report = manifest.verify_all()
        if not report.ok:
            raise AssetManifestError(
                "asset validation failed: " + ", ".join(report.codes)
            )
    if icons is not None:
        icon_report = icons.verify_all()
        if not icon_report.ok:
            raise AssetManifestError(
                "icon validation failed: " + ", ".join(icon_report.codes)
            )
    return AssetCatalog(tuple(manifests), icons)


def _render_legacy_deck(validated: ValidatedDeck) -> str:
    if not isinstance(validated, ValidatedDeck):
        raise TypeError("render_deck requires ValidatedDeck")
    deck = validated.deck
    brand = resolve_brand(str(deck.metadata.get("brand_profile") or "") or None)
    assets = _catalog(deck.scenario, brand)
    total = len(deck.slides)
    slides = "".join(
        RENDERERS[slide.role](slide, deck, assets, brand, index, total)
        for index, slide in enumerate(deck.slides, start=1)
    )
    title = html.escape(str(deck.metadata.get("title", deck.deck_id)))
    normalized_classification, _ = normalize_classification(deck.metadata)
    canonical_classification = str(normalized_classification["classification"])
    structure_digest = structure_sha256(deck_structure(deck))
    if deck.scenario == "standard":
        trace_coverage = str(
            deck.metadata.get("source_trace_coverage", "missing")
        )
        if trace_coverage not in {"complete", "partial", "missing"}:
            trace_coverage = "partial"
        fact_assurance = str(
            deck.metadata.get("source_fact_assurance", "unverified")
        )
        if fact_assurance not in {
            "rendered-source",
            "primary-source-verified",
            "unverified",
        }:
            fact_assurance = "unverified"
        eligible = bool(
            trace_coverage == "complete"
            and fact_assurance
            in {"rendered-source", "primary-source-verified"}
            and not any(
                issue.code in LEGACY_SOURCE_ELIGIBILITY_ISSUE_CODES
                for issue in validated.report.issues
            )
        )
    else:
        if not deck.source_trace:
            trace_status = "missing"
        elif any(
            not trace.verified or trace.missing for trace in deck.source_trace
        ) or any(
            issue.code in LEGACY_SOURCE_ELIGIBILITY_ISSUE_CODES
            for issue in validated.report.issues
        ):
            trace_status = "unverified"
        else:
            trace_status = "verified"
        trace_coverage = (
            "missing"
            if trace_status == "missing"
            else "partial"
            if trace_status == "unverified"
            else "complete"
        )
        fact_assurance = (
            "primary-source-verified"
            if trace_status == "verified"
            else "unverified"
        )
        eligible = trace_status == "verified"
    editor_state = "verified" if eligible else "validation-required"
    trace_status = "verified" if eligible else "unverified"
    deck_digest_attribute = (
        f' data-deck-sha256="{validated.digest}"'
        if eligible
        else ""
    )
    media_manifest = str(deck.metadata.get("media_manifest", ""))
    media_attributes = (
        f' data-media-manifest="{html.escape(media_manifest)}"'
        f' data-media-bundle-id="{html.escape(str(deck.metadata.get("media_bundle_id", "")))}"'
        f' data-media-deck-file="{html.escape(str(deck.metadata.get("media_deck_file", "")))}"'
        if media_manifest
        else ""
    )
    save_attributes = (
        ' disabled aria-disabled="true" title="此演示包含外置媒体，请从结构化源文件重新生成"'
        if media_manifest
        else ""
    )
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no">
<title>{title}</title>
<style>
{render_styles(brand)}
</style>
</head>
<body data-export-progress="true" data-preset="Kingdee" data-kingdee-artifact="legacy" data-kingdee-artifact-version="1" data-scenario="{html.escape(deck.scenario)}" data-deck-id="{html.escape(deck.deck_id)}" data-policy-version="1" data-brand-contract="{html.escape(brand.id)}" data-classification="{html.escape(canonical_classification)}" data-editor-state="{editor_state}" data-source-trace-status="{trace_status}" data-source-trace-coverage="{trace_coverage}" data-source-fact-assurance="{fact_assurance}"{deck_digest_attribute} data-structure-sha256="{structure_digest}"{media_attributes}>
<main class="deck-viewport" aria-label="Kingdee presentation">
  <div class="deck-stage">{slides}</div>
</main>
<div class="slide-counter sr-only" data-counter aria-live="polite">1 / {total}</div>
<div class="progress-bar" data-progress aria-hidden="true"></div>
<nav class="nav-dots" data-nav-dots aria-label="Slide navigation"></nav>
<div class="edit-actions">
  <button class="edit-toggle" type="button" data-action="edit" aria-label="编辑" title="编辑" aria-pressed="false">&#9998;</button>
  <button class="edit-save" type="button" data-action="save" aria-label="保存 HTML" title="保存 HTML"{save_attributes}>&#8595;</button>
</div>
<button id="present-btn" type="button" data-action="present" aria-label="Present" title="Present (F5)">&#9654;</button>
<button id="present-exit" type="button" data-action="present-exit" aria-label="Exit presentation" title="Exit presentation">&#10005;</button>
<div id="present-counter" data-present-counter aria-hidden="true">1 / {total}</div>
<script>
{RUNTIME_JS}
</script>
</body>
</html>"""


def render_deck(
    validated: ValidatedDeck,
    *,
    editor_mode: str = "legacy",
    runtime_version: str = "1.0.0",
) -> str:
    if editor_mode not in {"legacy", "structured"}:
        raise ValueError(f"unsupported editor_mode: {editor_mode}")
    legacy_html = _render_legacy_deck(validated)
    if editor_mode == "legacy":
        return legacy_html

    from kingdee_slide.editor.compiler import compile_editor_doc

    doc = compile_editor_doc(validated, runtime_version=runtime_version)
    return render_structured_html_for_doc(doc, legacy_html=legacy_html)


def render_structured_html_for_doc(doc, *, legacy_html: str | None = None) -> str:
    """Render a structured-mode HTML artifact directly from an existing
    EditorDoc, preserving that doc's own documentId/revision/provenance/
    hash triple exactly as given rather than compiling a fresh "verified"
    document from a ValidatedDeck.

    This is the save-path counterpart to render_deck(editor_mode=
    "structured"): render_deck always produces a brand-new, first-time-
    verified EditorDoc (compile_editor_doc's provenance.state is always
    "verified"), which is correct for initial generation but would
    silently discard an Agent/browser patch's "validation-required"
    state and its own already-computed hashes if reused for the save
    round trip. Task 7's controlled single-file save calls this instead.
    """

    from bs4 import BeautifulSoup

    from kingdee_slide.editor.compiler import _projection_html
    from kingdee_slide.editor.reconcile import (
        assert_snapshot_matches_doc,
        render_structured_shell,
    )
    from kingdee_slide.validation.structure import structured_structure_sha256

    if legacy_html is None:
        legacy_html = _projection_html(doc)
    html_text = render_structured_shell(legacy_html, doc)
    soup = BeautifulSoup(html_text, "html.parser")
    assert soup.body is not None
    soup.body["data-kingdee-artifact"] = "structured"
    soup.body["data-runtime-version"] = doc["runtimeVersion"]
    soup.body["data-document-sha256"] = doc["documentHash"]
    soup.body["data-static-snapshot-sha256"] = doc["staticSnapshotHash"]
    soup.body["data-integrity-sha256"] = doc["integrityHash"]
    soup.body["data-editor-state"] = doc["provenance"]["state"]
    soup.body["data-source-trace-status"] = (
        "verified"
        if doc["provenance"]["state"] in {"verified", "verified-after-edit"}
        else "unverified"
    )
    soup.body["data-structure-sha256"] = structured_structure_sha256(doc)
    if soup.head is not None:
        style_tag = soup.new_tag("style", id="kingdee-structured-styles")
        style_tag.string = _STRUCTURED_RUNTIME_CSS
        soup.head.append(style_tag)
        csp_meta = soup.new_tag("meta")
        csp_meta["http-equiv"] = "Content-Security-Policy"
        csp_meta["content"] = _STRUCTURED_CSP
        soup.head.insert(0, csp_meta)
    runtime_script = soup.new_tag("script", id="kingdee-structured-runtime")
    runtime_script.string = _STRUCTURED_RUNTIME_JS
    soup.body.append(runtime_script)
    html_text = str(soup)
    assert_snapshot_matches_doc(html_text, doc)
    return html_text
