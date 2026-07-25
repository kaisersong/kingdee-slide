from __future__ import annotations

import json
from pathlib import Path

import pytest
from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright

from kingdee_slide.delivery import _validate_report_payload
from kingdee_slide.errors import ContractError
from kingdee_slide.pipeline import generate_file
from kingdee_slide.scenarios.standard import build_deck
from kingdee_slide.validation.browser import BrowserRuntimeResult, DEFAULT_VIEWPORTS
from kingdee_slide.validation.issues import ValidationReport


def _standard_input(*, closing: dict[str, object]) -> dict[str, object]:
    return {
        "metadata": {
            "deck_id": "quality-followup",
            "brand_profile": "group-standard-2024",
            "title": "质量闭环",
        },
        "sections": [
            {
                "title": "结论",
                "slides": [
                    {
                        "title": "结论页",
                        "components": [
                            {"kind": "statement", "data": {"text": "正文"}}
                        ],
                    }
                ],
            }
        ],
        "closing": closing,
        "legal": False,
    }


def _browser_payload(
    *, slide_ids: tuple[str, ...], runtime_value: bool = True
) -> dict[str, object]:
    runtime = {
        key: runtime_value
        for key in BrowserRuntimeResult().to_dict()
    }

    def slide_payload(
        slide_id: str,
        width: int,
        height: int,
    ) -> dict[str, object]:
        return {
            "slide_id": slide_id,
            "state_measurements": [
                {
                    "state": state,
                    "viewport": f"{width}x{height}",
                    "overflow": False,
                    "overlap": False,
                    "safe_area_violation": False,
                    "framed_in_viewport": True,
                    "visible": True,
                    "text_length": 1,
                    "collisions": [],
                }
                for state in ("normal", "editing", "presenting")
            ],
        }

    return {
        "ok": True,
        "issues": [],
        "evidence": {
            "run_id": "run-quality-followup",
            "artifact_sha256": "a" * 64,
        },
        "runtime": dict(runtime),
        "viewports": [
            {
                "width": width,
                "height": height,
                "runtime": dict(runtime),
                "slides": [
                    slide_payload(slide_id, width, height)
                    for slide_id in slide_ids
                ],
            }
            for width, height in DEFAULT_VIEWPORTS
        ],
        "screenshots": [
            f"{width}x{height}-slide-{index:02d}.png"
            for width, height in DEFAULT_VIEWPORTS
            for index in range(1, len(slide_ids) + 1)
        ],
    }


def test_group_standard_closing_notes_are_preserved_but_not_visible(
    tmp_path: Path,
) -> None:
    note = "综合结论只进入演讲备注，不挤占致谢页。"
    source = tmp_path / "input.json"
    source.write_text(
        json.dumps(_standard_input(closing={"title": "谢谢", "notes": note})),
        encoding="utf-8",
    )
    output = tmp_path / "deck.html"

    result = generate_file(
        "standard",
        source,
        output,
        browser_runner=lambda _: ValidationReport(),
    )

    assert result.ok, result.report.to_dict()
    closing = BeautifulSoup(
        output.read_text(encoding="utf-8"), "html.parser"
    ).select_one('[data-role="closing"]')
    assert closing is not None
    assert closing.get("data-notes") == note
    assert note not in closing.get_text(" ", strip=True)


def test_strict_standard_rejects_opaque_automatic_split() -> None:
    raw = _standard_input(closing={"title": "谢谢"})
    slide = raw["sections"][0]["slides"][0]  # type: ignore[index]
    slide["components"] = [  # type: ignore[index]
        {
            "kind": "simple-table",
            "data": {
                "columns": ["序号", "内容"],
                "rows": [[str(index), f"条目 {index}"] for index in range(9)],
            },
        }
    ]

    with pytest.raises(ContractError, match="automatic split"):
        build_deck(raw, strict=True)


def test_delivery_rejects_incomplete_aggregate_runtime_results() -> None:
    payload = _browser_payload(slide_ids=("slide-01",), runtime_value=False)

    with pytest.raises(ValueError, match="runtime"):
        _validate_report_payload(
            payload,
            name="browser",
            run_id="run-quality-followup",
            artifact_sha256="a" * 64,
            expected_slide_ids=("slide-01",),
        )


def test_delivery_rejects_incomplete_viewport_runtime_results() -> None:
    payload = _browser_payload(slide_ids=("slide-01",))
    payload["viewports"][0]["runtime"]["arrow_navigation"] = False  # type: ignore[index]

    with pytest.raises(ValueError, match="viewport runtime"):
        _validate_report_payload(
            payload,
            name="browser",
            run_id="run-quality-followup",
            artifact_sha256="a" * 64,
            expected_slide_ids=("slide-01",),
        )


def test_delivery_rejects_browser_slides_that_do_not_match_artifact() -> None:
    payload = _browser_payload(slide_ids=("slide-01",))

    with pytest.raises(ValueError, match="slides"):
        _validate_report_payload(
            payload,
            name="browser",
            run_id="run-quality-followup",
            artifact_sha256="a" * 64,
            expected_slide_ids=("slide-01", "slide-02"),
        )


def test_delivery_rejects_duplicate_viewport_or_incomplete_screenshots() -> None:
    payload = _browser_payload(slide_ids=("slide-01",))
    payload["viewports"].append(payload["viewports"][0])  # type: ignore[union-attr]

    with pytest.raises(ValueError, match="canonical viewports"):
        _validate_report_payload(
            payload,
            name="browser",
            run_id="run-quality-followup",
            artifact_sha256="a" * 64,
            expected_slide_ids=("slide-01",),
        )

    payload = _browser_payload(slide_ids=("slide-01",))
    payload["screenshots"] = payload["screenshots"][:-1]  # type: ignore[index]
    with pytest.raises(ValueError, match="screenshots"):
        _validate_report_payload(
            payload,
            name="browser",
            run_id="run-quality-followup",
            artifact_sha256="a" * 64,
            expected_slide_ids=("slide-01",),
        )


def test_mobile_navigation_dots_stay_inside_the_navigation_window(
    tmp_path: Path,
) -> None:
    output = tmp_path / "standard-example.html"
    result = generate_file(
        "standard",
        "examples/standard-midyear-report.yaml",
        output,
        strict=True,
        browser_runner=lambda _: ValidationReport(),
    )
    assert result.ok, result.report.to_dict()

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 390, "height": 844})
        page.goto(output.as_uri())
        second_dot = page.locator(".nav-dot").nth(1)
        hit_target = second_dot.evaluate(
            """node => {
              const rect = node.getBoundingClientRect();
              return document.elementFromPoint(
                rect.left + rect.width / 2,
                rect.top + rect.height / 2
              ) === node;
            }"""
        )
        browser.close()

    assert hit_target
