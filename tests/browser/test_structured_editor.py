from __future__ import annotations

import json
import re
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


def test_structured_runtime_js_attribute_order_matches_snapshot_contract():
    """The JS runtime hardcodes attributeAllowlist order for hash parity
    with snapshot_from_html (JSON array order is part of the canonical
    hash, so this list must stay byte-for-byte in sync with the contract
    file, not just contain the same set)."""
    from kingdee_slide.editor.policy import load_snapshot_contract

    runtime_js = (
        ROOT / "kingdee_slide" / "editor" / "runtime.js"
    ).read_text(encoding="utf-8")
    match = re.search(
        r"CONTRACT_ATTRIBUTE_ORDER\s*=\s*\[(.*?)\];",
        runtime_js,
        re.DOTALL,
    )
    assert match is not None
    js_order = re.findall(r"'([^']+)'", match.group(1))
    assert js_order == load_snapshot_contract()["attributeAllowlist"]


def test_structured_runtime_navigates_and_reports_verified_status_with_no_network(
    tmp_path,
):
    artifact = tmp_path / "structured.html"
    artifact.write_text(_structured_html(), encoding="utf-8")
    console_errors: list[str] = []
    network_requests: list[str] = []

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        context = browser.new_context(viewport={"width": 1280, "height": 720})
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
                network_requests.append(request.url)
                if request.resource_type != "document"
                else None
            ),
        )
        page.goto(artifact.as_uri(), wait_until="load")
        page.wait_for_selector("[data-kd-structured-badge]")
        page.wait_for_function(
            "document.querySelector('[data-kd-structured-badge]')"
            ".className.includes('kd-structured-badge-ok')"
        )
        badge_text = page.eval_on_selector(
            "[data-kd-structured-badge]", "node => node.textContent"
        )
        assert badge_text == "已验证"

        first_active = page.eval_on_selector(
            ".slide.active", "node => node.id"
        )
        page.keyboard.press("ArrowRight")
        second_active = page.eval_on_selector(
            ".slide.active", "node => node.id"
        )
        assert first_active != second_active

        nav_dot_count = page.eval_on_selector_all(
            ".nav-dots .nav-dot", "nodes => nodes.length"
        )
        slide_count = page.eval_on_selector_all(
            "section.slide", "nodes => nodes.length"
        )
        assert nav_dot_count == slide_count

        assert page.eval_on_selector_all(
            "[contenteditable]", "nodes => nodes.length"
        ) == 0
        assert page.eval_on_selector(
            "body", "node => node.querySelector('.edit-actions')"
        ) is None
        assert page.evaluate("typeof window.saveFile") == "undefined"
        assert page.evaluate("typeof toggleEdit") == "undefined"
        browser.close()

    assert not console_errors
    assert not network_requests, json.dumps(network_requests, ensure_ascii=False)


def test_structured_runtime_detects_tampered_content_hash_mismatch(tmp_path):
    artifact = tmp_path / "structured.html"
    artifact.write_text(_structured_html(), encoding="utf-8")

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={"width": 1280, "height": 720})
        page.goto(artifact.as_uri(), wait_until="load")
        page.wait_for_function(
            "document.querySelector('[data-kd-structured-badge]')"
            ".className.includes('kd-structured-badge-ok')"
        )
        page.evaluate(
            """() => {
                const node = document.querySelector('[data-kd-binding]');
                node.textContent = node.textContent + '\\u3007tampered';
                window.__kdRerunIntegrityCheck();
            }"""
        )
        page.wait_for_function(
            "document.querySelector('[data-kd-structured-badge]')"
            ".className.includes('kd-structured-badge-warning')"
        )
        badge_text = page.eval_on_selector(
            "[data-kd-structured-badge]", "node => node.textContent"
        )
        assert badge_text == "内容已变更，待重新验证"
        browser.close()


def test_structured_csp_blocks_remote_and_unsafe_eval(tmp_path):
    artifact = tmp_path / "structured.html"
    artifact.write_text(_structured_html(), encoding="utf-8")
    soup = BeautifulSoup(artifact.read_text(encoding="utf-8"), "html.parser")
    meta = soup.select_one('meta[http-equiv="Content-Security-Policy"]')
    assert meta is not None
    policy = str(meta["content"])
    assert "'unsafe-eval'" not in policy
    assert "script-src 'sha256-" in policy
    assert "connect-src 'none'" in policy
    assert "default-src 'none'" in policy

    console_errors: list[str] = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={"width": 1280, "height": 720})
        page.on(
            "console",
            lambda message: (
                console_errors.append(message.text)
                if message.type == "error"
                else None
            ),
        )
        page.goto(artifact.as_uri(), wait_until="load")
        injected_ran = page.evaluate(
            """() => {
                try {
                    const script = document.createElement('script');
                    script.textContent = 'window.__kdInjected = true;';
                    document.body.appendChild(script);
                    return window.__kdInjected === true;
                } catch (error) {
                    return false;
                }
            }"""
        )
        browser.close()

    # `script-src` allows only the one known-good inline script by exact
    # hash (no 'unsafe-inline', no 'unsafe-eval'), so an injected inline
    # script never runs at all. That is a strictly stronger guarantee than
    # "eval is blocked": there is no page-context script execution path
    # left for eval/new Function to run from in the first place. (CDP's
    # own Runtime.evaluate, which Playwright's page.evaluate() uses, is
    # exempt from page CSP in every browser -- the same reason the DevTools
    # console still works on a strict-CSP page -- so it cannot be used here
    # to demonstrate an in-page eval restriction.)
    assert injected_ran is False
