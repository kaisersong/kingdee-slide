from __future__ import annotations

import html
from pathlib import Path

from kingdee_slide.brand.assets import AssetManifest, AssetManifestError, load_asset_manifest
from kingdee_slide.brand.contract import KINGDEE_BRAND
from kingdee_slide.validation.ir import ValidatedDeck
from kingdee_slide.validation.structure import deck_structure, structure_sha256

from .layouts import RENDERERS
from .runtime import RUNTIME_JS
from .styles import render_styles


class AssetCatalog:
    def __init__(self, brand: AssetManifest, scenario: AssetManifest | None = None) -> None:
        self.brand = brand
        self.scenario = scenario

    def data_url(self, key: str) -> str:
        if key in self.brand.assets:
            return self.brand.data_url(key)
        if self.scenario and key in self.scenario.assets:
            return self.scenario.data_url(key)
        raise KeyError(f"unknown render asset: {key}")


def _catalog(scenario: str) -> AssetCatalog:
    root = Path(__file__).resolve().parents[2]
    brand = load_asset_manifest(root / "assets/brand/manifest.json")
    scenario_manifest = None
    if scenario == "meeting-report":
        scenario_manifest = load_asset_manifest(
            root / "assets/scenarios/meeting-report/2026-midyear/manifest.json"
        )
    for manifest in (brand, scenario_manifest):
        if manifest is None:
            continue
        report = manifest.verify_all()
        if not report.ok:
            raise AssetManifestError(
                "asset validation failed: " + ", ".join(report.codes)
            )
    return AssetCatalog(brand, scenario_manifest)


def render_deck(validated: ValidatedDeck) -> str:
    if not isinstance(validated, ValidatedDeck):
        raise TypeError("render_deck requires ValidatedDeck")
    deck = validated.deck
    assets = _catalog(deck.scenario)
    total = len(deck.slides)
    slides = "".join(
        RENDERERS[slide.role](slide, deck, assets.data_url, index, total)
        for index, slide in enumerate(deck.slides, start=1)
    )
    title = html.escape(str(deck.metadata.get("title", deck.deck_id)))
    structure_digest = structure_sha256(deck_structure(deck))
    trace_issue_codes = {
        "meeting_source_trace_missing",
        "meeting_source_trace_uncovered",
        "source_missing",
        "source_trace_missing",
        "source_unverified",
    }
    if not deck.source_trace:
        trace_status = "missing"
    elif any(
        not trace.verified or trace.missing for trace in deck.source_trace
    ) or any(issue.code in trace_issue_codes for issue in validated.report.issues):
        trace_status = "unverified"
    else:
        trace_status = "verified"
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no">
<title>{title}</title>
<style>
{render_styles(KINGDEE_BRAND)}
</style>
</head>
<body data-export-progress="true" data-preset="Kingdee" data-scenario="{html.escape(deck.scenario)}" data-deck-id="{html.escape(deck.deck_id)}" data-policy-version="1" data-brand-contract="{html.escape(KINGDEE_BRAND.id)}" data-source-trace-status="{trace_status}" data-deck-sha256="{validated.digest}" data-structure-sha256="{structure_digest}">
<main class="deck-viewport" aria-label="Kingdee presentation">
  <div class="deck-stage">{slides}</div>
</main>
<div class="slide-counter sr-only" data-counter aria-live="polite">1 / {total}</div>
<div class="progress-bar" data-progress aria-hidden="true"></div>
<nav class="nav-dots" data-nav-dots aria-label="Slide navigation"></nav>
<div class="edit-hotzone" data-edit-hotzone aria-hidden="true"></div>
<div class="edit-actions">
  <button class="edit-toggle" type="button" data-action="edit" aria-label="Toggle edit mode" aria-pressed="false">&#9998; Edit</button>
  <button class="edit-save" type="button" data-action="save" aria-label="Save HTML">&#8595; Save</button>
</div>
<button id="present-btn" type="button" data-action="present" aria-label="Present" title="Present (F5)">&#9654;</button>
<button id="present-exit" type="button" data-action="present-exit" aria-label="Exit presentation" title="Exit presentation">&#10005;</button>
<div id="present-counter" data-present-counter aria-hidden="true">1 / {total}</div>
<script>
{RUNTIME_JS}
</script>
</body>
</html>"""
