from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import Any

import pytest
import yaml
from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright

from kingdee_slide.ir import Component, KingdeeDeck, Slide
from kingdee_slide.pipeline import generate_file
from kingdee_slide.renderer.html import render_deck
from kingdee_slide.scenarios.standard import STANDARD_SCENARIO
from kingdee_slide.validation.browser import (
    BrowserQAReport,
    BrowserSlideResult,
    BrowserViewportResult,
    _STRETCHED_SURFACE_DENSITY_POLICY,
    run_browser_qa,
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
        "closing": {},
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


def _render_info_card_density_case(
    tmp_path: Path,
    *,
    name: str,
    items: list[dict[str, str]],
) -> Path:
    source = tmp_path / f"{name}.yaml"
    output = tmp_path / f"{name}.html"
    payload = _complete_standard_payload()
    payload["sections"][0]["slides"][0]["components"] = [
        {
            "kind": "info-cards",
            "data": {"items": items},
            "source_refs": ["trace-body"],
        }
    ]
    source.write_text(
        yaml.safe_dump(payload, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    generated = generate_file(
        "standard",
        source,
        output,
        browser_runner=_passing_browser_runner,
    )
    assert generated.ok, generated.report.to_dict()
    return output


def test_browser_qa_warns_for_stretched_high_surface_low_semantic_cards(
    tmp_path: Path,
):
    output = _render_info_card_density_case(
        tmp_path,
        name="stretched-card",
        items=[{"title": "短", "text": "少"}],
    )
    output.write_text(
        output.read_text(encoding="utf-8").replace(
            "</style>",
            """
.info-card {
  height: 100% !important;
  min-height: 100% !important;
}
</style>
""",
            1,
        ),
        encoding="utf-8",
    )

    result = run_browser_qa(output, viewports=[(1280, 720)])
    content = next(slide for slide in result.slides if slide.role == "content")
    stretched_issues = [
        issue
        for issue in result.report.issues
        if issue.code == "stretched_surface_density"
    ]

    assert stretched_issues, {
        "surface_occupancy": content.occupancy,
        "semantic_occupancy": content.semantic_occupancy,
        "surface_to_semantic_ratio": content.surface_to_semantic_ratio,
        "codes": result.report.codes,
    }
    issue = stretched_issues[0]
    assert result.ok, result.report.to_dict()
    assert content.occupancy >= 0.85
    assert content.semantic_occupancy <= 0.04
    assert content.surface_to_semantic_ratio >= 16
    assert issue.severity == "warning"
    assert issue.details == {
        "state": "normal",
        "viewport": "1280x720",
        "surface_occupancy": content.occupancy,
        "semantic_occupancy": content.semantic_occupancy,
        "surface_to_semantic_ratio": content.surface_to_semantic_ratio,
        "policy_version": "stretched-surface-density-v1",
        "thresholds": {
            "surface_occupancy_min": 0.85,
            "semantic_occupancy_max": 0.04,
            "surface_to_semantic_ratio_min": 16.0,
        },
    }


def test_browser_qa_does_not_warn_for_semantically_filled_cards(tmp_path: Path):
    output = _render_info_card_density_case(
        tmp_path,
        name="filled-cards",
        items=[
            {
                "title": "统一业务上下文",
                "text": "把权限、数据与流程放进同一受控运行环境，支持连续任务。",
            },
            {
                "title": "沉淀规模化方法",
                "text": "复用经过验证的业务模板，并持续记录来源、执行和交付证据。",
            },
        ],
    )

    result = run_browser_qa(output, viewports=[(1280, 720)])
    content = next(slide for slide in result.slides if slide.role == "content")

    assert result.ok, result.report.to_dict()
    assert not (
        content.occupancy >= 0.85
        and content.semantic_occupancy <= 0.04
        and content.surface_to_semantic_ratio >= 16
    ), content.to_dict()
    assert "stretched_surface_density" not in result.report.codes


def test_stretched_surface_density_policy_is_calibrated_by_versioned_browser_corpus(
    tmp_path: Path,
):
    fixture_path = (
        Path(__file__).parent
        / "fixtures/density-calibration/stretched-surface-density-v1/corpus.json"
    )
    corpus = json.loads(fixture_path.read_text(encoding="utf-8"))
    cases = corpus["cases"]
    deck = KingdeeDeck(
        deck_id="stretched-surface-density-v1",
        scenario="standard",
        metadata={
            "title": "拉伸表面密度校准",
            "classification": "04-internal",
        },
        slides=(
            Slide(
                id="density-cover",
                role="cover",
                title="拉伸表面密度校准",
            ),
            *(
                Slide(
                    id=case["slide_id"],
                    role="content",
                    title=case["title"],
                    components=(
                        Component(
                            kind=case["component"]["kind"],
                            data=case["component"]["data"],
                        ),
                    ),
                )
                for case in cases
            ),
            Slide(id="density-closing", role="closing", title="谢谢"),
        ),
    )
    output = tmp_path / "density-corpus.html"
    output.write_text(
        render_deck(
            validate_deck_or_raise(
                deck,
                scenario=STANDARD_SCENARIO,
            )
        ),
        encoding="utf-8",
    )

    result = run_browser_qa(output, viewports=[(1280, 720)])
    slides = {slide.slide_id: slide for slide in result.slides}
    warnings = {
        issue.slide_id: issue
        for issue in result.report.issues
        if issue.code == "stretched_surface_density"
    }
    thresholds = corpus["thresholds"]

    assert corpus["version"] == "stretched-surface-density-v1"
    assert corpus["viewport"] == "1280x720"
    assert {
        case["component"]["kind"]
        for case in cases
    } == {
        "statement",
        "quote",
        "image",
        "metrics",
        "process",
        "info-cards",
        "bullet-list",
    }
    candidate_mismatches = {}
    warning_mismatches = {}
    for case in cases:
        slide = slides[case["slide_id"]]
        numeric_candidate = (
            slide.occupancy >= thresholds["surface_occupancy_min"]
            and slide.semantic_occupancy
            <= thresholds["semantic_occupancy_max"]
            and slide.surface_to_semantic_ratio
            >= thresholds["surface_to_semantic_ratio_min"]
        )
        if numeric_candidate is not case["expected_numeric_candidate"]:
            candidate_mismatches[case["slide_id"]] = {
                "expected": case["expected_numeric_candidate"],
                "surface_occupancy": slide.occupancy,
                "semantic_occupancy": slide.semantic_occupancy,
                "surface_to_semantic_ratio": slide.surface_to_semantic_ratio,
            }
        warned = case["slide_id"] in warnings
        if warned is not case["expected_warning"]:
            warning_mismatches[case["slide_id"]] = {
                "expected": case["expected_warning"],
                "actual": warned,
            }
        if case["expected_warning"]:
            issue = warnings.get(case["slide_id"])
            if issue is None:
                continue
            assert issue.severity == "warning"
            assert issue.details["policy_version"] == corpus["version"]
            assert issue.details["thresholds"] == thresholds
            assert issue.details["state"] == "normal"
            assert issue.details["viewport"] == corpus["viewport"]
    assert not candidate_mismatches, candidate_mismatches
    assert not warning_mismatches, warning_mismatches
    assert result.ok, result.report.to_dict()
    assert set(_STRETCHED_SURFACE_DENSITY_POLICY["component_roles"]) == set(
        corpus["applicable_roles"]
    )
    assert {
        key: _STRETCHED_SURFACE_DENSITY_POLICY[key]
        for key in thresholds
    } == thresholds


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


def test_saved_html_downgrades_state_and_removes_formal_deck_hash(tmp_path: Path):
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
    assert saved_body["data-editor-state"] == "validation-required"
    assert saved_body["data-source-trace-status"] == "unverified"
    assert not saved_body.has_attr("data-deck-sha256")
