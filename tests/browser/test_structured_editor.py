from __future__ import annotations

import json
from pathlib import Path

import yaml
from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright

from kingdee_slide.renderer.html import render_deck
from kingdee_slide.scenarios.standard import STANDARD_SCENARIO
from kingdee_slide.scenarios.standard.normalize import normalize_standard
from kingdee_slide.scenarios.standard.plan import plan_standard
from kingdee_slide.validation.ir import validate_deck_or_raise


ROOT = Path(__file__).resolve().parents[2]


def _structured_html() -> str:
    raw = yaml.safe_load(
        (ROOT / "tests/fixtures/standard-identity-v1.yaml").read_text(
            encoding="utf-8"
        )
    )
    model = normalize_standard(raw)
    validated = validate_deck_or_raise(
        plan_standard(model),
        scenario=STANDARD_SCENARIO,
        model=model,
    )
    return render_deck(
        validated,
        editor_mode="structured",
        runtime_version="1.0.0",
    )


def test_structured_markup_has_one_no_js_fallback_and_no_static_hidden_slides():
    soup = BeautifulSoup(_structured_html(), "html.parser")

    fallback = soup.select("[data-kd-fallback-root]")
    assert len(fallback) == 1
    assert fallback[0]["id"] == "kingdee-fallback"
    assert fallback[0].find_parent("noscript") is not None
    assert not soup.select("section.slide[aria-hidden]")
    assert all(
        str(slide.get("aria-label", "")).strip()
        for slide in soup.select("section.slide")
    )


def test_javascript_disabled_pages_are_vertical_nonoverlapping_and_scrollable(
    tmp_path,
):
    artifact = tmp_path / "structured.html"
    artifact.write_text(_structured_html(), encoding="utf-8")
    console_errors: list[str] = []
    subresources: list[str] = []

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        context = browser.new_context(
            java_script_enabled=False,
            viewport={"width": 1280, "height": 720},
        )
        page = context.new_page()
        page.on(
            "console",
            lambda message: (
                console_errors.append(message.text)
                if message.type == "error"
                else None
            ),
        )
        page.on(
            "request",
            lambda request: (
                subresources.append(request.url)
                if request.resource_type != "document"
                else None
            ),
        )
        page.goto(artifact.as_uri(), wait_until="load")
        evidence = page.eval_on_selector_all(
            "section.slide",
            """slides => slides.map(slide => {
              const rect = slide.getBoundingClientRect();
              return {
                id: slide.id,
                text: (slide.innerText || "").trim(),
                top: rect.top + scrollY,
                bottom: rect.bottom + scrollY,
                width: rect.width,
                height: rect.height,
                aria: slide.getAttribute("aria-label") || "",
              };
            })""",
        )
        assert evidence
        assert all(item["text"] and item["aria"] for item in evidence)
        assert all(item["width"] > 0 and item["height"] > 0 for item in evidence)
        assert all(
            current["bottom"] <= following["top"]
            for current, following in zip(evidence, evidence[1:])
        )
        assert all(
            current["top"] < following["top"]
            for current, following in zip(evidence, evidence[1:])
        )
        scroll_height = page.evaluate("document.documentElement.scrollHeight")
        assert scroll_height >= evidence[-1]["bottom"]
        page.evaluate("scrollTo(0, document.documentElement.scrollHeight)")
        assert page.eval_on_selector(
            "section.slide:last-of-type",
            """slide => {
              const rect = slide.getBoundingClientRect();
              return rect.bottom > 0 && rect.top < innerHeight;
            }""",
        )
        screenshot = page.screenshot(full_page=True)
        assert len(screenshot) > 1000
        browser.close()

    assert not console_errors
    assert not subresources, json.dumps(subresources, ensure_ascii=False)
