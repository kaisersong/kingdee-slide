from __future__ import annotations

import base64
from pathlib import Path
from typing import Any

import pytest
import yaml
from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright

from kingdee_slide.ir import KingdeeDeck, Slide
from kingdee_slide.pipeline import generate_file
from kingdee_slide.renderer.html import render_deck
from kingdee_slide.scenarios.standard import STANDARD_SCENARIO
from kingdee_slide.validation.browser import (
    BrowserQAReport,
    BrowserSlideResult,
    BrowserViewportResult,
)
from kingdee_slide.validation.html import validate_html_text
from kingdee_slide.validation.ir import validate_deck_or_raise
from kingdee_slide.validation.issues import ValidationReport


def _passing_browser_runner(path: Path) -> ValidationReport:
    assert path.is_file()
    return ValidationReport()


def _complete_standard_payload() -> dict[str, Any]:
    title = "平台统一上下文后才能稳定放大智能价值"
    body = "统一权限、数据与业务上下文，让智能体在受控边界内完成连续任务"
    return {
        "metadata": {
            "deck_id": "duplicate-cover-identity",
            "title": "企业办公平台重塑",
            "subtitle": "AI 提效浪潮下的选型判断",
            "speaker": "金蝶云之家",
            "department": "金蝶云之家",
        },
        "presentation_contract": {
            "audience": "企业管理者与数字化负责人",
            "objective": "解释企业办公平台在 AI 时代的选型变化",
            "decision_or_action": "形成平台评估框架",
            "duration_minutes": 10,
            "target_slides": 4,
            "long_deck_reason": "",
        },
        "source_registry": [
            {
                "id": "old-html",
                "kind": "rendered-source",
                "file_name": "旧版演示.html",
                "sha256": "a" * 64,
                "assurance": "rendered-source",
            }
        ],
        "sections": [
            {
                "title": "判断依据",
                "slides": [
                    {
                        "title": title,
                        "layout": "wide",
                        "intent": {
                            "evidence_refs": ["trace-title", "trace-body"],
                            "implication": "管理者需要先评估平台上下文能力",
                        },
                        "source_refs": ["trace-title", "trace-body"],
                        "components": [
                            {
                                "kind": "statement",
                                "data": {"text": body},
                                "source_refs": ["trace-body"],
                            }
                        ],
                    }
                ],
            }
        ],
        "closing": {"title": "谢谢"},
        "legal": False,
        "source_trace": [
            {
                "id": "trace-title",
                "field_path": "sections[0].slides[0].title",
                "field_pointer": "/sections/0/slides/0/title",
                "source_excerpt": title,
                "transform": "copy",
                "verified": True,
                "missing": False,
                "source_id": "old-html",
                "locator": {"page": 4},
            },
            {
                "id": "trace-body",
                "field_path": "sections[0].slides[0].components[0].data.text",
                "field_pointer": "/sections/0/slides/0/components/0/data/text",
                "source_excerpt": body,
                "transform": "copy",
                "verified": True,
                "missing": False,
                "source_id": "old-html",
                "locator": {"page": 4},
            },
        ],
    }


def _sample_browser_slide(**overrides: Any) -> BrowserSlideResult:
    values: dict[str, Any] = {
        "slide_id": "slide-04",
        "role": "content",
        "title_line_count": 1,
        "title_font_size": 36.0,
        "body_font_sizes": (24.0,),
        "label_font_sizes": (),
        "subtitle_font_sizes": (),
        "footer_font_sizes": (12.0,),
        "computed_font_family": "Microsoft YaHei",
        "cover_fields": (),
        "component_roles": ("statement",),
        "overflow": False,
        "overlap": False,
        "safe_area_violation": False,
        "framed_in_viewport": True,
        "title_balanced": True,
        "occupancy": 0.72,
        "empty_grid_slots": 0,
        "semantic_occupancy": 0.21,
        "surface_to_semantic_ratio": 3.4286,
    }
    values.update(overrides)
    return BrowserSlideResult(**values)


def _render_minimal_editable_deck() -> str:
    deck = KingdeeDeck(
        deck_id="saved-source-status",
        scenario="standard",
        metadata={"title": "保存状态检查"},
        slides=(
            Slide(id="slide-01", role="cover", title="保存状态检查"),
            Slide(id="slide-02", role="closing", title="谢谢"),
        ),
    )
    return render_deck(
        validate_deck_or_raise(
            deck,
            scenario=STANDARD_SCENARIO,
        )
    )


def test_html_validation_warns_for_large_duplicate_inline_assets_and_payload():
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="1" height="1">'
        '<rect width="1" height="1"/>'
        f'<!--{"x" * (140 * 1024)}--></svg>'
    ).encode()
    repeated_uri = (
        "data:image/svg+xml;base64," + base64.b64encode(svg).decode("ascii")
    )
    filler = "正文" * (3 * 1024 * 1024 // len("正文"))
    html = (
        "<!doctype html><html><body>"
        f'<img src="{repeated_uri}" alt=""><img src="{repeated_uri}" alt="">'
        f"<p>{filler}</p></body></html>"
    )

    report = validate_html_text(html)

    assert report.ok
    assert {
        "duplicate_inline_asset",
        "artifact_payload_large",
    }.issubset(set(report.codes))
    assert all(
        issue.severity == "warning"
        for issue in report.issues
        if issue.code in {"duplicate_inline_asset", "artifact_payload_large"}
    )


def test_browser_report_serializes_surface_and_semantic_occupancy_together():
    slide = _sample_browser_slide()
    report = BrowserQAReport(
        report=ValidationReport(),
        viewports=(BrowserViewportResult(1280, 720, (slide,)),),
    )

    slide_payload = slide.to_dict()
    report_slide_payload = report.to_dict()["viewports"][0]["slides"][0]

    for payload in (slide_payload, report_slide_payload):
        assert payload["surface_occupancy"] == pytest.approx(0.72)
        assert payload["semantic_occupancy"] == pytest.approx(0.21)
        assert payload["surface_to_semantic_ratio"] == pytest.approx(3.4286)


@pytest.mark.parametrize("strict", [False, True], ids=["relaxed", "strict"])
def test_duplicate_standard_cover_identity_renders_once_and_warns(
    tmp_path: Path,
    strict: bool,
):
    source = tmp_path / f"{'strict' if strict else 'relaxed'}.yaml"
    output = tmp_path / f"{'strict' if strict else 'relaxed'}.html"
    source.write_text(
        yaml.safe_dump(
            _complete_standard_payload(),
            allow_unicode=True,
            sort_keys=False,
        ),
        encoding="utf-8",
    )

    result = generate_file(
        "standard",
        source,
        output,
        strict=strict,
        browser_runner=_passing_browser_runner,
    )

    assert result.ok, result.report.to_dict()
    duplicate_issues = [
        issue
        for issue in result.report.issues
        if issue.code == "cover_identity_duplicate"
    ]
    assert len(duplicate_issues) == 1
    assert duplicate_issues[0].severity == "warning"
    cover = BeautifulSoup(
        output.read_text(encoding="utf-8"),
        "html.parser",
    ).select_one('[data-role="cover"]')
    assert [
        identity.get_text(" ", strip=True)
        for identity in cover.select("[data-cover-field]")
        if identity.get_text(" ", strip=True) == "金蝶云之家"
    ] == ["金蝶云之家"]


def test_saved_html_marks_source_status_as_edited_unvalidated(tmp_path: Path):
    source = tmp_path / "editable.html"
    source.write_text(_render_minimal_editable_deck(), encoding="utf-8")

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        context = browser.new_context(
            accept_downloads=True,
            viewport={"width": 1280, "height": 720},
        )
        page = context.new_page()
        page.goto(source.as_uri())
        page.evaluate("() => document.body.classList.add('editing')")
        with page.expect_download(timeout=5000) as download_info:
            page.click('[data-action="save"]')
        saved_path = tmp_path / "saved.html"
        download_info.value.save_as(saved_path)
        saved_html = Path(saved_path).read_text(encoding="utf-8")
        browser.close()

    saved_body = BeautifulSoup(saved_html, "html.parser").body
    assert saved_body["data-source-trace-status"] == "edited-unvalidated"
