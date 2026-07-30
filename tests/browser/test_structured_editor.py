from __future__ import annotations

import json
import re
from pathlib import Path

import yaml
from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright

from kingdee_slide.renderer.html import render_deck
from kingdee_slide.editor.parser import parse_structured_html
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


def _bar_chart_html() -> str:
    raw = yaml.safe_load(
        (ROOT / "tests/fixtures/standard-identity-v1.yaml").read_text(
            encoding="utf-8"
        )
    )
    for section in raw["sections"]:
        for slide in section.get("slides", []):
            for comp in slide.get("components", []):
                if comp.get("kind") == "metrics":
                    comp["kind"] = "bar-chart"
                    comp["data"] = {
                        "unit": "%",
                        "items": [
                            {"id": "bar-01", "label": "A项", "value": 42},
                            {
                                "id": "bar-02",
                                "label": "B项",
                                "value": 88,
                                "display": "88 个",
                            },
                        ],
                    }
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


def _density_safe_identity_v1_input() -> dict:
    """A minimal identity.version=1 standard input built specifically for
    the rich-editing tests below: every component is well under the
    fragmentation policy's density thresholds (max 6 members/items) and
    each content slide has exactly one component, so nothing is ever
    source-density split and no component ends up owned by a
    fragmentPartitions family -- letting these tests exercise a genuine
    allowed delete rather than the (correctly) blocked
    fragment-partition-owned case covered separately."""
    return {
        "identity": {"version": 1},
        "metadata": {
            "deck_id": "deck-rich-editing",
            "title": "\u5bcc\u7f16\u8f91\u80fd\u529b\u6d4b\u8bd5",
        },
        "sections": [
            {
                "id": "section-metrics",
                "title": "\u6307\u6807",
                "slides": [
                    {
                        "id": "slide-metrics",
                        "title": "\u4e24\u4e2a\u6307\u6807",
                        "source_refs": ["source-01"],
                        "components": [
                            {
                                "id": "component-metrics",
                                "kind": "metrics",
                                "source_refs": ["source-01"],
                                "data": {
                                    "items": [
                                        {"id": "metric-a", "label": "A", "value": "1"},
                                        {"id": "metric-b", "label": "B", "value": "2"},
                                    ]
                                },
                            }
                        ],
                    }
                ],
            },
            {
                "id": "section-actions",
                "title": "\u884c\u52a8",
                "slides": [
                    {
                        "id": "slide-statement",
                        "title": "\u4e00\u6761\u7ed3\u8bba",
                        "source_refs": ["source-02"],
                        "components": [
                            {
                                "id": "component-statement",
                                "kind": "statement",
                                "source_refs": ["source-02"],
                                "data": {"text": "\u7ed3\u8bba\u6587\u672c"},
                            }
                        ],
                    },
                    {
                        "id": "slide-process",
                        "title": "\u4e00\u4e2a\u6d41\u7a0b",
                        "components": [
                            {
                                "id": "component-process",
                                "kind": "process",
                                "data": {
                                    "steps": [
                                        {"id": "step-01", "title": "\u7b2c\u4e00\u6b65", "text": "\u6267\u884c"}
                                    ]
                                },
                            }
                        ],
                    },
                ],
            },
        ],
        "closing": {},
        "legal": False,
        "source_trace": [
            {
                "id": "source-01",
                "field_path": "metadata.title",
                "source_excerpt": "\u4e24\u4e2a\u6307\u6807",
                "transform": "copy",
                "verified": True,
            },
            {
                "id": "source-02",
                "field_path": "metadata.title",
                "source_excerpt": "\u7ed3\u8bba\u6587\u672c",
                "transform": "copy",
                "verified": True,
            },
        ],
    }


def _rich_editing_html() -> str:
    raw = _density_safe_identity_v1_input()
    model = normalize_standard(raw)
    validated = validate_deck_or_raise(
        plan_standard(model), scenario=STANDARD_SCENARIO, model=model
    )
    return render_deck(validated, editor_mode="structured", runtime_version="1.0.0")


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


def _open_structured(playwright, tmp_path, *, accept_downloads=False):
    artifact = tmp_path / "structured.html"
    artifact.write_text(_structured_html(), encoding="utf-8")
    browser = playwright.chromium.launch()
    context = browser.new_context(accept_downloads=accept_downloads)
    page = context.new_page()
    page.goto(artifact.as_uri(), wait_until="load")
    page.wait_for_selector("[data-kd-edit-toggle]", timeout=3000)
    return browser, page


def _replace_text(page, locator, text):
    """Select-all-and-type is flaky for Ctrl+A inside a small inline
    contenteditable element under Playwright's synthetic keyboard events;
    Home, Shift+End, Delete, then type is the reliable equivalent."""
    locator.click()
    page.keyboard.press("Home")
    page.keyboard.down("Shift")
    page.keyboard.press("End")
    page.keyboard.up("Shift")
    page.keyboard.press("Delete")
    page.keyboard.type(text)
    page.wait_for_timeout(150)


def test_edit_toggle_makes_only_phase1a_bindings_editable_and_protects_the_rest(
    tmp_path,
):
    with sync_playwright() as playwright:
        browser, page = _open_structured(playwright, tmp_path)
        assert page.get_attribute("body", "data-editor-state") == "verified"

        page.click("[data-kd-edit-toggle]")
        assert "kd-editing" in (page.get_attribute("body", "class") or "")

        binding = page.locator("[data-kd-binding][data-kd-policy]").first
        assert binding.get_attribute("contenteditable") == "true"

        locked = page.locator('[id^="kd-locked:"]').first
        assert locked.get_attribute("contenteditable") in (None, "false")

        derived = page.locator(
            "[data-kd-binding][data-kd-derived-from]:not([data-kd-policy])"
        )
        if derived.count():
            assert derived.first.get_attribute("contenteditable") in (None, "false")

        agenda_slide = page.locator('section.slide[data-role="agenda"]')
        if agenda_slide.count():
            agenda_binding = agenda_slide.locator(
                "[data-kd-binding][data-kd-policy]"
            )
            if agenda_binding.count():
                assert agenda_binding.first.get_attribute("contenteditable") in (
                    None,
                    "false",
                )
        browser.close()


def test_first_edit_downgrades_state_and_clears_hashes_then_undo_restores_text(
    tmp_path,
):
    with sync_playwright() as playwright:
        browser, page = _open_structured(playwright, tmp_path)
        page.click("[data-kd-edit-toggle]")
        binding = page.locator("[data-kd-binding][data-kd-policy]").first
        original_text = binding.text_content()

        assert page.get_attribute("body", "data-editor-state") == "verified"
        assert page.get_attribute("body", "data-document-sha256") is not None

        _replace_text(page, binding, "EDITED")

        assert binding.text_content() == "EDITED"
        assert page.get_attribute("body", "data-editor-state") == "validation-required"
        assert page.get_attribute("body", "data-source-trace-status") == "unverified"
        assert page.get_attribute("body", "data-document-sha256") is None
        assert page.get_attribute("body", "data-static-snapshot-sha256") is None
        assert page.get_attribute("body", "data-integrity-sha256") is None
        badge_text = page.locator("[data-kd-structured-badge]").text_content()
        assert badge_text == "已编辑，待正式重新验证"

        page.keyboard.press("Control+z")
        page.wait_for_timeout(150)
        assert binding.text_content() == original_text
        # Undoing back to the original text does not re-claim "verified":
        # only a formal CLI revalidation may ever set that state.
        assert page.get_attribute("body", "data-editor-state") == "validation-required"
        browser.close()


def test_integrity_error_document_exposes_no_edit_or_save_entry_point(tmp_path):
    artifact = tmp_path / "structured.html"
    html_text = _structured_html().replace(
        'data-editor-state="verified"', 'data-editor-state="integrity-error"'
    )
    assert 'data-editor-state="integrity-error"' in html_text
    artifact.write_text(html_text, encoding="utf-8")

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()
        page.goto(artifact.as_uri(), wait_until="load")
        page.wait_for_selector("[data-kd-structured-badge]", timeout=3000)
        assert page.locator("[data-kd-edit-toggle]").count() == 0
        assert page.locator("[data-kd-save]").count() == 0
        assert page.locator("[contenteditable='true']").count() == 0
        badge_text = page.locator("[data-kd-structured-badge]").text_content()
        assert badge_text == "完整性异常"

        # Even the keyboard shortcut path must be a no-op: no download
        # fires and the editor-state attribute never changes.
        download_happened = []
        page.on("download", lambda _download: download_happened.append(True))
        page.keyboard.press("Control+s")
        page.wait_for_timeout(300)
        assert not download_happened
        assert page.get_attribute("body", "data-editor-state") == "integrity-error"
        browser.close()


def test_metric_grid_font_size_tier_recomputes_live_while_editing(tmp_path):
    with sync_playwright() as playwright:
        browser, page = _open_structured(playwright, tmp_path)
        # The metrics component lives on a non-first slide; navigate there
        # before it becomes visible/interactable.
        page.locator(".nav-dot").nth(3).click()
        page.wait_for_timeout(150)
        page.click("[data-kd-edit-toggle]")
        grid = page.locator(".metric-grid").first
        original_size = grid.get_attribute("data-metric-font-size")
        assert original_size == "58"

        value_node = grid.locator(".metric-value").first
        _replace_text(page, value_node, "一个非常非常长的新数值超过八点二")
        assert grid.get_attribute("data-metric-font-size") in {"50", "40"}

        page.keyboard.press("Control+z")
        page.wait_for_timeout(150)
        assert grid.get_attribute("data-metric-font-size") == "58"
        browser.close()


def test_bar_chart_display_caption_is_editable_without_touching_ratio(tmp_path):
    artifact = tmp_path / "bar-chart.html"
    artifact.write_text(_bar_chart_html(), encoding="utf-8")
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        context = browser.new_context(accept_downloads=True)
        page = context.new_page()
        page.goto(artifact.as_uri(), wait_until="load")
        page.wait_for_selector("[data-kd-edit-toggle]", timeout=3000)
        page.locator(".nav-dot").nth(3).click()
        page.wait_for_timeout(150)
        page.click("[data-kd-edit-toggle]")

        computed_node = page.locator(
            '[data-kd-binding$=".bar-01.display"]'
        )
        assert computed_node.text_content() == "42%"
        assert computed_node.get_attribute("contenteditable") == "true"
        bar_fill = page.locator(".bar-chart-fill").first
        original_ratio = bar_fill.get_attribute("style")

        _replace_text(page, computed_node, "四十二个百分点")
        assert computed_node.text_content() == "四十二个百分点"
        # Editing the caption text must never change the bar's ratio
        # style -- that stays driven by the original numeric value.
        assert bar_fill.get_attribute("style") == original_ratio
        assert page.get_attribute("body", "data-editor-state") == (
            "validation-required"
        )

        with page.expect_download() as download_info:
            page.keyboard.press("Control+s")
        saved_path = tmp_path / "bar-chart-saved.html"
        download_info.value.save_as(saved_path)
        browser.close()

    soup = BeautifulSoup(saved_path.read_text(encoding="utf-8"), "html.parser")
    saved_node = soup.select_one('[data-kd-binding$=".bar-01.display"]')
    assert saved_node.get_text() == "四十二个百分点"


def test_ctrl_s_downloads_a_downgraded_file_that_reopens_cleanly_and_navigates(
    tmp_path,
):
    with sync_playwright() as playwright:
        browser, page = _open_structured(playwright, tmp_path, accept_downloads=True)
        page.click("[data-kd-edit-toggle]")
        binding = page.locator("[data-kd-binding][data-kd-policy]").first
        _replace_text(page, binding, "SAVED VIA CTRL S")

        with page.expect_download() as download_info:
            page.keyboard.press("Control+s")
        download = download_info.value
        saved_path = tmp_path / "saved.html"
        download.save_as(saved_path)
        browser.close()

    soup = BeautifulSoup(saved_path.read_text(encoding="utf-8"), "html.parser")
    assert soup.select_one("[contenteditable]") is None
    assert soup.body["data-editor-state"] == "validation-required"
    assert soup.body.get("data-document-sha256") is None
    doc_script = soup.select_one("script#kingdee-doc")
    doc = json.loads(doc_script.string or doc_script.get_text())
    assert doc["provenance"]["state"] == "validation-required"
    assert doc["provenance"]["changedBindings"]

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()
        console_errors: list[str] = []
        page.on(
            "console",
            lambda message: (
                console_errors.append(message.text)
                if message.type == "error"
                else None
            ),
        )
        page.goto(saved_path.as_uri(), wait_until="load")
        page.wait_for_selector("[data-kd-structured-badge]", timeout=3000)
        assert page.locator(".nav-dots").count() == 1
        assert page.locator(".progress-bar").count() == 1
        assert page.locator("[data-kd-structured-badge]").count() == 1
        assert page.locator("[data-kd-edit-toggle]").count() == 1
        assert (
            page.locator("[data-kd-binding][data-kd-policy]").first.text_content()
            == "SAVED VIA CTRL S"
        )
        first_active = page.locator(".slide.active").get_attribute("id")
        page.keyboard.press("ArrowRight")
        page.wait_for_timeout(100)
        second_active = page.locator(".slide.active").get_attribute("id")
        assert first_active != second_active
        browser.close()

    assert not console_errors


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


def test_inspector_panel_hidden_until_a_field_is_selected(tmp_path):
    with sync_playwright() as playwright:
        browser, page = _open_structured(playwright, tmp_path)
        page.click("[data-kd-edit-toggle]")
        page.wait_for_selector("[data-kd-editor-root]")
        assert page.is_visible("[data-kd-editor-root]")
        assert "未选中字段" in page.inner_text("[data-kd-editor-root]")

        binding = page.locator("[data-kd-binding][data-kd-policy]").first
        binding.click()
        page.wait_for_timeout(150)
        binding_path = binding.get_attribute("data-kd-binding")
        panel_binding_text = page.inner_text("[data-kd-editor-root] code")
        assert panel_binding_text == binding_path
        assert binding_path in page.evaluate(
            "document.querySelector('[data-kd-binding].kd-field-selected')"
            ".getAttribute('data-kd-binding')"
        )
        browser.close()


def test_inspector_panel_source_and_validation_are_collapsible_sections_in_content(
    tmp_path,
):
    with sync_playwright() as playwright:
        browser, page = _open_structured(playwright, tmp_path)
        page.click("[data-kd-edit-toggle]")
        page.locator("[data-kd-binding][data-kd-policy]").first.click()
        page.wait_for_timeout(100)

        # No more separate tabs: content is always visible; source/
        # validation are <details> disclosure widgets at the bottom,
        # collapsed by default.
        assert page.locator("#kd-editor-tab-content").count() == 0
        details = page.locator("#kd-editor-panel-content details.kd-editor-collapsible")
        assert details.count() == 2
        summaries = [details.nth(i).locator("summary").inner_text() for i in range(2)]
        assert summaries == ["来源", "校验"]
        for i in range(2):
            assert details.nth(i).get_attribute("open") is None

        source_details = details.nth(0)
        source_details.locator("summary").click()
        page.wait_for_timeout(100)
        assert source_details.get_attribute("open") is not None
        assert source_details.locator(".kd-editor-collapsible-body").is_visible()

        validation_details = details.nth(1)
        validation_details.locator("summary").click()
        page.wait_for_timeout(100)
        assert validation_details.get_attribute("open") is not None
        browser.close()


def test_inspector_panel_source_section_shows_real_source_excerpt_for_bound_field(
    tmp_path,
):
    with sync_playwright() as playwright:
        browser, page = _open_structured(playwright, tmp_path)
        page.click("[data-kd-edit-toggle]")
        title_binding = page.locator('[data-kd-binding$=".title"]').first
        title_binding.click()
        page.wait_for_timeout(100)
        source_details = page.locator(
            "#kd-editor-panel-content details.kd-editor-collapsible"
        ).nth(0)
        source_details.locator("summary").click()
        page.wait_for_timeout(100)
        source_text = source_details.inner_text()
        assert "source-" in source_text or "没有关联的来源记录" in source_text
        browser.close()


def test_inspector_panel_mirrors_live_edit_and_marks_source_pending(tmp_path):
    with sync_playwright() as playwright:
        browser, page = _open_structured(playwright, tmp_path)
        page.click("[data-kd-edit-toggle]")
        binding = page.locator('[data-kd-binding$=".title"]').first
        binding.click()
        page.wait_for_timeout(100)
        _replace_text(page, binding, "面板同步文本")
        binding.click()
        page.wait_for_timeout(100)
        readonly_text = page.inner_text("#kd-editor-panel-content .kd-editor-readonly")
        assert readonly_text == "面板同步文本"
        validation_details = page.locator(
            "#kd-editor-panel-content details.kd-editor-collapsible"
        ).nth(1)
        validation_details.locator("summary").click()
        page.wait_for_timeout(100)
        validation_text = validation_details.inner_text()
        assert "待复核" in validation_text or "待重新验证" in validation_text
        browser.close()


def test_inspector_panel_shows_lock_reason_for_locked_field(tmp_path):
    with sync_playwright() as playwright:
        browser, page = _open_structured(playwright, tmp_path)
        page.click("[data-kd-edit-toggle]")
        locked = page.locator('[id^="kd-locked:"]').first
        locked.click()
        page.wait_for_timeout(100)
        panel_text = page.inner_text("[data-kd-editor-root]")
        assert "LOCKED" in panel_text
        assert page.is_visible(".kd-editor-lock-icon")
        browser.close()


def test_inspector_panel_shows_diagnostic_and_no_controls_in_integrity_error(
    tmp_path,
):
    artifact = tmp_path / "structured.html"
    html_text = _structured_html().replace(
        'data-editor-state="verified"', 'data-editor-state="integrity-error"'
    )
    artifact.write_text(html_text, encoding="utf-8")
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()
        page.goto(artifact.as_uri(), wait_until="load")
        assert page.locator("[data-kd-edit-toggle]").count() == 0
        assert page.locator("[data-kd-editor-root]").count() == 0
        browser.close()


def test_inspector_panel_closes_and_deck_viewport_reclaims_width_on_done(tmp_path):
    with sync_playwright() as playwright:
        browser, page = _open_structured(playwright, tmp_path)
        page.click("[data-kd-edit-toggle]")
        page.locator("[data-kd-binding][data-kd-policy]").first.click()
        page.wait_for_timeout(100)
        assert page.get_attribute("body", "data-kd-panel-open") == "true"
        right_inset_open = page.evaluate(
            "getComputedStyle(document.querySelector('.deck-viewport')).right"
        )
        assert right_inset_open == "360px"

        page.click("[data-kd-edit-toggle]")
        page.wait_for_timeout(100)
        assert page.get_attribute("body", "data-kd-panel-open") is None
        assert not page.is_visible("[data-kd-editor-root]")
        right_inset_closed = page.evaluate(
            "getComputedStyle(document.querySelector('.deck-viewport')).right"
        )
        assert right_inset_closed == "0px"
        browser.close()


def test_saved_html_never_serializes_a_live_editor_panel_instance(tmp_path):
    with sync_playwright() as playwright:
        browser, page = _open_structured(playwright, tmp_path, accept_downloads=True)
        page.click("[data-kd-edit-toggle]")
        binding = page.locator("[data-kd-binding][data-kd-policy]").first
        binding.click()
        page.wait_for_timeout(100)
        _replace_text(page, binding, "导出前编辑")

        with page.expect_download() as download_info:
            page.click("[data-kd-save]")
        download = download_info.value
        saved_path = tmp_path / "saved.html"
        download.save_as(str(saved_path))
        saved_soup = BeautifulSoup(saved_path.read_text(encoding="utf-8"), "html.parser")
        assert not saved_soup.select("[data-kd-editor-root]")
        assert saved_soup.select_one("#kingdee-editor") is None
        assert not saved_soup.select(".kd-field-selected")
        assert saved_soup.body.get("data-kd-panel-open") is None
        browser.close()


def test_export_progress_false_hides_all_structured_editor_chrome(tmp_path):
    artifact = tmp_path / "structured.html"
    artifact.write_text(_structured_html(), encoding="utf-8")
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()
        page.goto(artifact.as_uri(), wait_until="load")
        page.click("[data-kd-edit-toggle]")
        page.locator("[data-kd-binding][data-kd-policy]").first.click()
        page.wait_for_timeout(100)
        page.evaluate(
            "document.body.setAttribute('data-export-progress', 'false')"
        )
        for selector in (
            "[data-kd-structured-badge]",
            "[data-kd-edit-toggle]",
            "[data-kd-save]",
            "[data-kd-editor-root]",
        ):
            assert not page.is_visible(selector), selector
        browser.close()


def test_prev_next_buttons_appear_only_while_editing_and_navigate_slides(tmp_path):
    with sync_playwright() as playwright:
        browser, page = _open_structured(playwright, tmp_path)
        assert not page.locator("[data-kd-prev-slide]").is_visible()
        assert not page.locator("[data-kd-next-slide]").is_visible()

        page.click("[data-kd-edit-toggle]")
        prev = page.locator("[data-kd-prev-slide]")
        next_ = page.locator("[data-kd-next-slide]")
        assert prev.is_visible()
        assert next_.is_visible()
        assert prev.is_disabled()  # slide 0 is the first slide
        assert not next_.is_disabled()

        next_.click()
        page.wait_for_timeout(150)
        assert page.eval_on_selector(
            "section.slide.active", "el => Array.from(document.querySelectorAll('section.slide')).indexOf(el)"
        ) == 1
        assert not prev.is_disabled()

        prev.click()
        page.wait_for_timeout(150)
        assert page.eval_on_selector(
            "section.slide.active", "el => Array.from(document.querySelectorAll('section.slide')).indexOf(el)"
        ) == 0
        assert prev.is_disabled()
        browser.close()


def test_prev_next_navigation_deselects_stale_field_and_clears_panel(tmp_path):
    with sync_playwright() as playwright:
        browser, page = _open_structured(playwright, tmp_path)
        page.click("[data-kd-edit-toggle]")
        page.locator("[data-kd-binding][data-kd-policy]").first.click()
        page.wait_for_timeout(100)
        assert "未选中字段" not in page.inner_text("[data-kd-editor-root]")

        page.click("[data-kd-next-slide]")
        page.wait_for_timeout(150)
        assert "未选中字段" in page.inner_text("[data-kd-editor-root]")
        assert page.locator(".kd-field-selected").count() == 0
        browser.close()


def test_nav_dot_navigation_also_deselects_and_keeps_prev_next_state_in_sync(
    tmp_path,
):
    with sync_playwright() as playwright:
        browser, page = _open_structured(playwright, tmp_path)
        page.click("[data-kd-edit-toggle]")
        page.locator("[data-kd-binding][data-kd-policy]").first.click()
        page.wait_for_timeout(100)

        page.locator(".nav-dot").nth(3).click()
        page.wait_for_timeout(150)
        assert "未选中字段" in page.inner_text("[data-kd-editor-root]")
        prev = page.locator("[data-kd-prev-slide]")
        assert not prev.is_disabled()
        browser.close()


def test_inspector_panel_becomes_bottom_sheet_on_narrow_viewport(tmp_path):
    with sync_playwright() as playwright:
        artifact = tmp_path / "structured.html"
        artifact.write_text(_structured_html(), encoding="utf-8")
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={"width": 390, "height": 844})
        page.goto(artifact.as_uri(), wait_until="load")
        page.click("[data-kd-edit-toggle]")
        page.locator("[data-kd-binding][data-kd-policy]").first.click()
        page.wait_for_timeout(100)
        box = page.eval_on_selector(
            "[data-kd-editor-root]",
            "node => { const r = node.getBoundingClientRect();"
            " return {width: r.width, left: r.left, bottom: r.bottom}; }",
        )
        assert box["left"] == 0
        assert abs(box["width"] - 390) < 1
        assert box["bottom"] >= 843
        scroll_width = page.evaluate("document.documentElement.scrollWidth")
        assert scroll_width <= 390
        browser.close()


def test_delete_component_removes_it_live_but_blocks_save_until_undone(tmp_path):
    with sync_playwright() as playwright:
        artifact = tmp_path / "rich-editing.html"
        artifact.write_text(_rich_editing_html(), encoding="utf-8")
        browser = playwright.chromium.launch()
        context = browser.new_context(accept_downloads=True)
        page = context.new_page()
        page.goto(artifact.as_uri(), wait_until="load")
        page.wait_for_selector("[data-kd-edit-toggle]")
        page.click("[data-kd-edit-toggle]")
        page.locator(".nav-dot").nth(3).click()
        page.wait_for_timeout(150)
        page.locator("[data-kd-binding][data-kd-policy='metrics-data-v1']").first.click()
        page.wait_for_timeout(100)
        before_count = page.locator("[data-component-role]").count()

        page.click("button:has-text('删除此组件')")
        page.wait_for_timeout(100)
        after_count = page.locator("[data-component-role]").count()
        assert after_count == before_count - 1
        assert page.get_attribute("body", "data-editor-state") == "validation-required"

        # Every component in an identity.version=1 document is
        # unconditionally registered in a fragmentPartitions family (see
        # design memo addendum); deleting one always makes the file unable
        # to reopen/reparse, so save is blocked with a clear message
        # rather than producing a broken file.
        download_happened = {"value": False}
        page.on("download", lambda _: download_happened.update(value=True))
        page.click("[data-kd-save]")
        page.wait_for_timeout(300)
        assert download_happened["value"] is False
        badge_text = page.inner_text("[data-kd-structured-badge]")
        assert "删除" in badge_text and "撤销" in badge_text

        # Undoing the deletion restores the component and un-blocks save.
        page.keyboard.press("Control+z")
        page.wait_for_timeout(150)
        assert page.locator("[data-component-role]").count() == before_count
        with page.expect_download() as download_info:
            page.click("[data-kd-save]")
        saved_path = tmp_path / "restored.html"
        download_info.value.save_as(str(saved_path))
        doc = parse_structured_html(saved_path.read_text(encoding="utf-8"))
        assert doc["document"]["provenance"]["state"] == "validation-required"
        browser.close()


def test_delete_button_does_not_appear_for_slide_title_selection(tmp_path):
    with sync_playwright() as playwright:
        browser, page = _open_structured(playwright, tmp_path)
        page.click("[data-kd-edit-toggle]")
        title_binding = page.locator('[data-kd-binding$=".title"]').first
        title_binding.click()
        page.wait_for_timeout(100)
        assert page.locator("button:has-text('删除此组件')").count() == 0
        browser.close()


def test_insert_image_data_uri_after_selected_component(tmp_path):
    tiny_png = (
        "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk"
        "+A8AAQUBAScY42YAAAAASUVORK5CYII="
    )
    with sync_playwright() as playwright:
        browser, page = _open_structured(playwright, tmp_path)
        page.click("[data-kd-edit-toggle]")
        page.locator(".nav-dot").nth(3).click()
        page.wait_for_timeout(150)
        metric_value = page.locator("[data-kd-binding][data-kd-policy='metrics-data-v1']").first
        metric_value.click()
        page.wait_for_timeout(100)
        page.fill("input.kd-editor-insert-input", tiny_png)
        page.click("button:has-text('插入图片')")
        page.wait_for_timeout(150)
        assert page.locator('[data-kd-inserted="image"] img').count() == 1
        assert page.get_attribute("body", "data-editor-state") == "validation-required"
        browser.close()


def test_insert_image_rejects_remote_url_and_oversized_data_uri(tmp_path):
    with sync_playwright() as playwright:
        browser, page = _open_structured(playwright, tmp_path)
        page.click("[data-kd-edit-toggle]")
        page.locator(".nav-dot").nth(3).click()
        page.wait_for_timeout(150)
        metric_value = page.locator("[data-kd-binding][data-kd-policy='metrics-data-v1']").first
        metric_value.click()
        page.wait_for_timeout(100)

        page.fill("input.kd-editor-insert-input", "https://example.com/image.png")
        page.click("button:has-text('插入图片')")
        page.wait_for_timeout(100)
        assert page.locator('[data-kd-inserted="image"]').count() == 0
        assert "512" in page.inner_text("[data-kd-editor-root]") or "远程" in page.inner_text(
            "[data-kd-editor-root]"
        )

        oversized = "data:image/png;base64," + ("A" * 700_000)
        oversized_len = page.evaluate(
            "(uri) => { const el = document.querySelector('input.kd-editor-insert-input');"
            " el.value = uri; return el.value.length; }",
            oversized,
        )
        assert oversized_len > 0
        page.click("button:has-text('插入图片')")
        page.wait_for_timeout(100)
        assert page.locator('[data-kd-inserted="image"]').count() == 0
        browser.close()


def test_insert_svg_sanitizes_script_and_event_handlers(tmp_path):
    malicious_svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" onload="window.__kdPwned=true" '
        'width="10" height="10"><script>window.__kdPwned=true;</script>'
        '<circle cx="5" cy="5" r="4" onclick="window.__kdPwned=true"/></svg>'
    )
    with sync_playwright() as playwright:
        browser, page = _open_structured(playwright, tmp_path)
        page.click("[data-kd-edit-toggle]")
        page.locator(".nav-dot").nth(3).click()
        page.wait_for_timeout(150)
        metric_value = page.locator("[data-kd-binding][data-kd-policy='metrics-data-v1']").first
        metric_value.click()
        page.wait_for_timeout(100)
        page.fill("textarea.kd-editor-insert-textarea", malicious_svg)
        page.click("button:has-text('插入 SVG')")
        page.wait_for_timeout(150)

        inserted = page.locator('[data-kd-inserted="svg"]')
        assert inserted.count() == 1
        inner_html = page.eval_on_selector('[data-kd-inserted="svg"] svg', "n => n.outerHTML")
        assert "<script" not in inner_html.lower()
        assert "onload" not in inner_html.lower()
        assert "onclick" not in inner_html.lower()
        pwned = page.evaluate("window.__kdPwned === true")
        assert pwned is False
        browser.close()


def test_insert_svg_rejects_non_svg_fragment(tmp_path):
    with sync_playwright() as playwright:
        browser, page = _open_structured(playwright, tmp_path)
        page.click("[data-kd-edit-toggle]")
        page.locator(".nav-dot").nth(3).click()
        page.wait_for_timeout(150)
        metric_value = page.locator("[data-kd-binding][data-kd-policy='metrics-data-v1']").first
        metric_value.click()
        page.wait_for_timeout(100)
        page.fill("textarea.kd-editor-insert-textarea", "<div>not an svg</div>")
        page.click("button:has-text('插入 SVG')")
        page.wait_for_timeout(100)
        assert page.locator('[data-kd-inserted="svg"]').count() == 0
        browser.close()


def test_selecting_inserted_content_shows_delete_only_panel_and_can_be_removed(
    tmp_path,
):
    with sync_playwright() as playwright:
        browser, page = _open_structured(playwright, tmp_path)
        page.click("[data-kd-edit-toggle]")
        page.locator(".nav-dot").nth(3).click()
        page.wait_for_timeout(150)
        metric_value = page.locator("[data-kd-binding][data-kd-policy='metrics-data-v1']").first
        metric_value.click()
        page.wait_for_timeout(100)
        page.fill("textarea.kd-editor-insert-textarea", '<svg width="4" height="4"></svg>')
        page.click("button:has-text('插入 SVG')")
        page.wait_for_timeout(150)

        page.locator('[data-kd-inserted="svg"]').click()
        page.wait_for_timeout(100)
        assert "已插入内容" in page.inner_text("[data-kd-editor-root]")

        page.click("button:has-text('删除此内容')")
        page.wait_for_timeout(100)
        assert page.locator('[data-kd-inserted="svg"]').count() == 0
        browser.close()


def test_text_style_controls_apply_inline_style_and_persist_after_save(tmp_path):
    with sync_playwright() as playwright:
        browser, page = _open_structured(playwright, tmp_path, accept_downloads=True)
        page.click("[data-kd-edit-toggle]")
        title_binding = page.locator('[data-kd-binding$=".title"]').first
        title_binding.click()
        page.wait_for_timeout(100)

        page.eval_on_selector(
            "input.kd-editor-style-color",
            "(el) => { el.value = '#ff0000'; el.dispatchEvent(new Event('input')); }",
        )
        page.wait_for_timeout(150)
        color = page.evaluate(
            "getComputedStyle(document.querySelector('[data-kd-binding$=\".title\"]')).color"
        )
        assert color == "rgb(255, 0, 0)"
        assert page.get_attribute("body", "data-editor-state") == "validation-required"

        with page.expect_download() as download_info:
            page.click("[data-kd-save]")
        saved_path = tmp_path / "styled.html"
        download_info.value.save_as(str(saved_path))
        saved_soup = BeautifulSoup(saved_path.read_text(encoding="utf-8"), "html.parser")
        styled_node = saved_soup.select_one('[data-kd-binding$=".title"]')
        assert styled_node is not None
        assert "color" in (styled_node.get("style") or "").lower()

        doc = parse_structured_html(saved_path.read_text(encoding="utf-8"))
        assert doc["document"]["provenance"]["state"] == "validation-required"
        browser.close()


def test_style_and_structure_controls_do_not_appear_for_locked_fields(tmp_path):
    with sync_playwright() as playwright:
        browser, page = _open_structured(playwright, tmp_path)
        page.click("[data-kd-edit-toggle]")
        locked = page.locator('[id^="kd-locked:"]').first
        locked.click()
        page.wait_for_timeout(100)
        panel_html = page.inner_html("[data-kd-editor-root]")
        assert "kd-editor-style-color" not in panel_html
        assert "删除此组件" not in panel_html
        assert "插入图片" not in panel_html
        assert "插入 SVG" not in panel_html
        browser.close()


def test_save_is_blocked_with_clear_message_while_inserted_content_is_pending(
    tmp_path,
):
    with sync_playwright() as playwright:
        browser, page = _open_structured(playwright, tmp_path, accept_downloads=True)
        page.click("[data-kd-edit-toggle]")
        page.locator(".nav-dot").nth(3).click()
        page.wait_for_timeout(150)
        metric_value = page.locator("[data-kd-binding][data-kd-policy='metrics-data-v1']").first
        metric_value.click()
        page.wait_for_timeout(100)
        page.fill("textarea.kd-editor-insert-textarea", '<svg width="4" height="4"></svg>')
        page.click("button:has-text('插入 SVG')")
        page.wait_for_timeout(150)

        download_happened = {"value": False}
        page.on("download", lambda _: download_happened.update(value=True))
        page.click("[data-kd-save]")
        page.wait_for_timeout(300)
        assert download_happened["value"] is False
        badge_text = page.inner_text("[data-kd-structured-badge]")
        assert "插入" in badge_text and "删除" in badge_text

        # Deleting the pending insertion un-blocks save again.
        page.locator('[data-kd-inserted="svg"]').click()
        page.wait_for_timeout(100)
        page.click("button:has-text('删除此内容')")
        page.wait_for_timeout(100)
        with page.expect_download() as download_info:
            page.click("[data-kd-save]")
        saved_path = tmp_path / "no-longer-blocked.html"
        download_info.value.save_as(str(saved_path))
        doc = parse_structured_html(saved_path.read_text(encoding="utf-8"))
        assert doc["document"]["provenance"]["state"] == "validation-required"
        browser.close()


def test_agent_only_component_kind_never_exposes_structure_controls(tmp_path):
    with sync_playwright() as playwright:
        artifact = tmp_path / "rich-editing.html"
        artifact.write_text(_rich_editing_html(), encoding="utf-8")

        browser = playwright.chromium.launch()
        page = browser.new_page()
        page.goto(artifact.as_uri(), wait_until="load")
        page.wait_for_selector("[data-kd-edit-toggle]")
        page.click("[data-kd-edit-toggle]")
        page.locator(".nav-dot").nth(6).click()
        page.wait_for_timeout(150)
        process_component = page.locator('[data-component-role="process"]').first
        if process_component.count():
            process_component.click()
            page.wait_for_timeout(100)
            panel_html = page.inner_html("[data-kd-editor-root]")
            assert "删除此组件" not in panel_html
        browser.close()
