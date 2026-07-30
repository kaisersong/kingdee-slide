# kingdee-slide

[中文文档](README.zh-CN.md)

Generate brand-, structure-, and browser-gated offline HTML presentation
decks for Kingdee (金蝶) business reporting scenarios, from structured YAML
or JSON input. Every production deck goes through the same strict
pipeline: source-trace evidence, layout/content contract validation, a
four-viewport headless-browser QA pass, and an atomic, content-addressed
delivery package — no hand-edited HTML, no unverified claims.

## What it produces

- A single self-contained `.html` file when all media is small enough to
  inline, or an `.html` + `<deck>.assets/` sidecar directory when the
  deck includes larger images or video.
- Decks are fully offline: no network requests, a `<noscript>` fallback
  for JavaScript-disabled viewing, and print/keyboard-friendly navigation.
- Every field that ends up on a slide is traceable back to a cited
  source excerpt (`source_registry` + `source_trace`), with an explicit,
  non-forgeable distinction between "mapping verified" and "fact
  verified against a primary source."

## Scenarios

- `standard` — business reviews, proposals, product/operations reports.
- `meeting-report` — meeting minutes, group discussions, closing
  summaries.

Both scenarios share the same brand contract, layout system, and
delivery pipeline; only their input schema and a handful of policy
rules differ. See `references/standard.md` and
`references/meeting-report.md`.

## Structured editor (opt-in)

Decks generated with `editor_mode="structured"` (default remains
`legacy`) ship with a small (< 180 KiB gzipped), fully offline, inline
runtime that adds:

- **Read-only verification**: a live integrity badge that recomputes the
  document's canonical hash from the current DOM and compares it
  against the value the generator embedded, entirely client-side.
- **In-browser editing** of the fields the Phase 1A policy registry
  explicitly allows (slide titles/subtitles, cover metadata, statement/
  bullet-list/info-cards text, metrics values/labels, bar-chart/
  donut-chart captions) — locked, derived, and agenda content stay
  read-only. The first real edit immediately downgrades the document's
  verification state and clears its cryptographic hashes; the runtime
  has no code path that can ever re-claim "verified."
- A **context inspector panel** that opens next to a selected field,
  showing its current value, character count, and — as collapsed-by-
  default disclosure sections — its cited source excerpt and live
  validation status. Prev/next buttons next to the edit toggle jump
  between slides while editing, always clearing any stale field
  selection first.
- **Rich component editing** for the same Phase 1A component kinds:
  deleting the selected component, inserting a `data:` image (local
  file or existing data URI, 512 KiB inline limit, never a remote URL)
  or a sanitized inline SVG after it, and a 4-property text style
  allowlist (color/size/family/weight). Deletions and insertions apply
  live with undo/redo, but every component in a structured document is
  tracked by an immutable, generation-time structural record, so save
  is blocked with a clear message while any such change is pending —
  undo it first, then save.
- **Undo/redo** (capped history) and **save-as** (download; never an
  in-place, silently-re-certified overwrite).
- An **Agent-facing optimistic-concurrency patch API**
  (`kingdee_slide.editor.patch.apply_patch_operations`) and a controlled
  single-file save CLI (`scripts/edit_document.py`) for programmatic
  edits, with compare-and-swap conflict detection.

The structured editor intentionally does not yet cover: sidecar/
large-media package editing, formal re-verification against original
source input, persisting deleted/inserted content through save, or the
`kai-html-export` PPTX/PNG/PDF export gate — those remain separate,
larger efforts.

## Requirements

- Python >= 3.11
- `PyYAML`, `beautifulsoup4`, `jsonschema`, `Pillow`
- `playwright` (for the browser QA gate and the test suite) with its
  Chromium browser installed (`playwright install chromium`)

## Install

```bash
git clone https://github.com/kaisersong/kingdee-slide.git
cd kingdee-slide
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[test]"
playwright install chromium
```

## Usage

```bash
# Generate (production mode is strict + evidence by default)
python3 scripts/generate.py --scenario standard --input input.yaml --output deck.html
python3 scripts/generate.py --scenario meeting-report --input meeting.yaml --output meeting.html

# Verify and package an already-generated deck
python3 scripts/verify_delivery.py deck.html --report deck.delivery-verify.json
python3 scripts/package_delivery.py deck.html --output deck.delivery.zip

# Diagnostic-only path for legacy inputs or smoke tests (not delivery-eligible)
python3 scripts/generate.py --scenario standard --input legacy.yaml --output diagnostic.html --relaxed --no-evidence

# Apply an Agent-authored patch to a structured-mode deck (optimistic CAS)
python3 scripts/edit_document.py deck.html --patch patch.json --output deck.html
```

Full authoring rules (component field names, character budgets, layout
contracts, source-trace requirements) live in `SKILL.md` and
`references/*.md` — read `references/content-rules.md`'s checklist
before writing YAML/JSON input; most failures are `strict`-mode fatal
checks that are cheaper to avoid up front than to discover through
trial and error.

## Testing

```bash
PYTHONPATH=. python3 -m pytest -q
```

The suite includes real headless-browser tests (Playwright/Chromium) for
generated decks and the structured editor's in-page behavior, alongside
unit and pipeline tests. Expect the full run to take on the order of
15-20 minutes.

## Project layout

- `kingdee_slide/` — the core library: scenario models, IR, brand
  contract, renderer, validation, delivery/release pipeline, and the
  structured editor (`kingdee_slide/editor/`).
- `scripts/` — CLI entry points (`generate.py`, `verify_delivery.py`,
  `package_delivery.py`, `edit_document.py`, and supporting tools).
- `references/` and `SKILL.md` — the authoring/policy documentation
  that the generator itself is validated against.
- `examples/` — sample input files.
- `tests/` — unit, pipeline, delivery, and browser test suites.
