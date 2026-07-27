from __future__ import annotations

from dataclasses import replace
import hashlib
import json
from pathlib import Path

import yaml
from bs4 import BeautifulSoup

from kingdee_slide.brand.assets import (
    AssetIssue,
    AssetManifestError,
    AssetValidationReport,
)
from kingdee_slide.ir import Component, KingdeeDeck, Slide
import kingdee_slide.pipeline as pipeline
from kingdee_slide.pipeline import generate_file
from kingdee_slide.renderer.html import render_deck
from kingdee_slide.scenarios.standard import STANDARD_SCENARIO
from kingdee_slide.validation.brand import validate_brand_html
from kingdee_slide.validation.browser import run_browser_qa
from kingdee_slide.validation.html import validate_html_text
from kingdee_slide.validation.ir import validate_deck_or_raise
from kingdee_slide.validation.issues import Issue, ValidationReport
from test_standard_quality_closure import _complete_standard_input


ROOT = Path(__file__).resolve().parents[1]


def standard_input(*, layout: str = "wide", components: list[dict] | None = None) -> dict:
    return {
        "metadata": {"title": "年度汇报", "subtitle": "经营复盘"},
        "sections": [
            {
                "title": "经营结果",
                "slides": [
                    {
                        "title": "聚焦客户价值",
                        "layout": layout,
                        "components": components
                        or [{"kind": "statement", "data": {"text": "持续形成价值"}}],
                    }
                ],
            }
        ],
        "closing": {"title": "谢谢"},
    }


def write_input(path: Path, raw: dict) -> None:
    path.write_text(yaml.safe_dump(raw, allow_unicode=True), encoding="utf-8")


def structured_retry_input() -> dict:
    raw = yaml.safe_load(
        (
            ROOT / "tests/fixtures/standard-identity-v1.yaml"
        ).read_text(encoding="utf-8")
    )
    raw["sections"][0]["slides"][0]["components"][0]["data"]["items"] = raw[
        "sections"
    ][0]["slides"][0]["components"][0]["data"]["items"][:4]
    raw["sections"][1]["slides"][0]["layout"] = "wide"
    raw["sections"][1]["slides"][0]["components"] = raw["sections"][1][
        "slides"
    ][0]["components"][:3]
    return raw


def strict_structured_metrics_input() -> dict:
    raw = _complete_standard_input()
    raw["identity"] = {"version": 1}
    raw["metadata"]["deck_id"] = "strict-metrics-retry"
    section = raw["sections"][0]
    section["id"] = "section-metrics"
    slide = section["slides"][0]
    slide["id"] = "slide-metrics"
    slide["layout"] = "wide"
    slide["components"] = [
        {
            "id": "component-metrics",
            "kind": "metrics",
            "source_refs": ["trace-body-01"],
            "data": {
                "items": [
                    {
                        "id": f"metric-{index:02d}",
                        "label": f"指标 {index}",
                        "value": str(index),
                    }
                    for index in range(1, 5)
                ]
            },
        }
    ]
    body_trace = next(
        trace
        for trace in raw["source_trace"]
        if trace["id"] == "trace-body-01"
    )
    body_trace.update(
        {
            "field_path": "sections[0].slides[0].components[0].data.items",
            "field_pointer": "/sections/0/slides/0/components/0/data/items",
            "source_excerpt": "指标 1 至指标 4",
        }
    )
    return raw


def minimum_html() -> str:
    deck = KingdeeDeck(
        deck_id="review-html",
        scenario="standard",
        metadata={"title": "年度汇报", "subtitle": "经营复盘"},
        slides=(
            Slide(id="slide-cover", role="cover", title="年度汇报"),
            Slide(id="slide-closing", role="closing", title="谢谢"),
        ),
    )
    return render_deck(validate_deck_or_raise(deck, scenario=STANDARD_SCENARIO))


class CapturedBrowserRunner:
    def __init__(self) -> None:
        self.calls = 0
        self.browser_report = None

    def __call__(self, path: Path):
        self.calls += 1
        if self.browser_report is None:
            self.browser_report = run_browser_qa(path, viewports=[(1280, 720)])
        return self.browser_report


def assert_live_calibration(runner: CapturedBrowserRunner, fixture_name: str) -> None:
    fixture = json.loads(
        (
            ROOT
            / "tests/fixtures/density-calibration"
            / f"{fixture_name}.json"
        ).read_text(encoding="utf-8")
    )
    assert runner.browser_report is not None
    actual = [
        slide.occupancy
        for slide in runner.browser_report.viewports[0].slides
        if slide.role == "content"
    ]
    assert actual == fixture["measurements"]["1280x720"]


def test_shipped_standard_example_passes_live_browser_gate(tmp_path: Path):
    output = tmp_path / "standard.html"
    runner = CapturedBrowserRunner()

    result = generate_file(
        "standard",
        ROOT / "examples/standard-midyear-report.yaml",
        output,
        browser_runner=runner,
    )

    assert result.ok, result.report.to_dict()
    assert output.is_file()
    assert runner.calls == 1
    assert_live_calibration(runner, "standard-sample")


def test_shipped_meeting_example_passes_live_browser_gate(tmp_path: Path):
    output = tmp_path / "meeting.html"
    runner = CapturedBrowserRunner()

    result = generate_file(
        "meeting-report",
        ROOT / "examples/midyear-group-report.yaml",
        output,
        browser_runner=runner,
    )

    assert result.ok, result.report.to_dict()
    assert output.is_file()
    assert runner.calls == 1
    assert_live_calibration(runner, "meeting-sample")


def test_meeting_cover_two_line_title_stays_in_safe_area(tmp_path: Path):
    source = tmp_path / "meeting.yaml"
    output = tmp_path / "meeting.html"
    raw = yaml.safe_load(
        (ROOT / "examples/midyear-group-report-acceptance.yaml").read_text(
            encoding="utf-8"
        )
    )
    title = "2026年金蝶集团中期经营分析与未来战略部署大会"
    raw["meeting"]["title"] = title
    raw["meeting"]["edition"] = "第12届"
    raw["source_trace"][0]["source_excerpt"] = title
    raw["source_trace"].append(
        {
            "id": "meeting-edition",
            "field_path": "meeting.edition",
            "source_excerpt": "第12届",
            "transform": "copy",
            "verified": True,
        }
    )
    write_input(source, raw)
    generated = generate_file(
        "meeting-report", source, output, browser_runner=lambda _: ValidationReport()
    )
    assert generated.ok, generated.report.to_dict()

    result = run_browser_qa(output, viewports=[(1280, 720)])
    cover = result.viewports[0].slides[0]

    assert result.ok, result.report.to_dict()
    assert cover.title_line_count == 2
    assert not cover.safe_area_violation


def test_three_image_mosaic_fills_declared_grid_without_empty_slot(tmp_path: Path):
    source = tmp_path / "mosaic.yaml"
    output = tmp_path / "mosaic.html"
    raw = standard_input(
        layout="image-mosaic",
        components=[
            {
                "kind": "image",
                "data": {"asset": asset, "alt": label, "caption": label},
            }
            for asset, label in (
                ("group-cover", "集团封面"),
                ("group-agenda", "集团目录"),
                ("group-section", "集团章节"),
            )
        ],
    )
    write_input(source, raw)
    generated = generate_file(
        "standard", source, output, browser_runner=lambda _: ValidationReport()
    )
    assert generated.ok, generated.report.to_dict()

    result = run_browser_qa(output, viewports=[(1280, 720), (390, 844)])
    content_slides = [
        next(slide for slide in viewport.slides if slide.role == "content")
        for viewport in result.viewports
    ]

    assert "empty_grid_slot" not in result.report.codes
    assert all(content.empty_grid_slots == 0 for content in content_slides)


def test_browser_report_cannot_alias_the_artifact(tmp_path: Path, monkeypatch):
    artifact = tmp_path / "deck.html"
    original = minimum_html()
    artifact.write_text(original, encoding="utf-8")
    monkeypatch.setattr(
        "kingdee_slide.validation.browser.browser_available",
        lambda: (False, "browser unavailable for test"),
    )

    result = run_browser_qa(artifact, report_path=artifact)

    assert not result.ok
    assert "path_alias" in result.report.codes
    assert artifact.read_text(encoding="utf-8") == original


def test_brand_font_gate_uses_body_cascade_not_first_unrelated_rule():
    html = """<!doctype html><html><head><style>
    .probe { font-family: "Microsoft YaHei", "微软雅黑"; }
    body { font-family: Arial, sans-serif !important; }
    </style></head><body data-preset="Kingdee">
    <section class="slide" data-role="cover"><h1 data-cover-field="title">年度汇报</h1></section>
    </body></html>"""

    assert "font_stack_order" in validate_brand_html(html).codes


def test_first_slide_role_and_structure_digest_cannot_be_renamed_silently():
    html = minimum_html()
    assert "data-structure-sha256=" in html
    mutated = html.replace('data-role="cover"', 'data-role="hero"', 1)

    static = validate_html_text(mutated)
    brand = validate_brand_html(mutated)

    assert "cover_role_identity" in static.codes
    assert "structure_digest_mismatch" in static.codes
    assert "cover_role_identity" in brand.codes


def test_expected_ir_compares_role_layout_and_component_roles():
    deck = KingdeeDeck(
        deck_id="expected-structure",
        scenario="standard",
        metadata={"title": "年度汇报"},
        slides=(
            Slide(id="slide-cover", role="cover", title="年度汇报"),
            Slide(id="slide-closing", role="closing", title="谢谢"),
        ),
    )
    html = render_deck(validate_deck_or_raise(deck, scenario=STANDARD_SCENARIO))
    mutated = html.replace('data-layout="closing"', 'data-layout="content"', 1)

    report = validate_html_text(mutated, expected_deck=deck)

    assert "slide_layout_mismatch" in report.codes


def test_static_gate_rejects_css_import_url_iframe_and_local_style_paths():
    html = """<!doctype html><html><head><style>
    @import url('https://example.com/theme.css');
    body { background-image: url('file:///Users/demo/private.png'); }
    </style></head><body><iframe src="https://example.com/embed"></iframe></body></html>"""

    report = validate_html_text(html)

    assert "external_dependency" in report.codes
    assert "absolute_local_path" in report.codes


def test_cover_policy_rejects_chinese_number_kpi_and_list_disguise():
    html = """<!doctype html><html><head><style>
    body { font-family: "Microsoft YaHei", "微软雅黑"; }
    </style></head><body data-preset="Kingdee">
    <section class="slide" data-role="cover">
      <h1 data-cover-field="title">四个 KPI</h1>
      <p data-cover-field="subtitle">客户规模突破一万家\n• 收入持续增长</p>
    </section></body></html>"""

    assert "cover_kpi_text" in validate_brand_html(html).codes


def test_identity_field_allows_separator_without_being_treated_as_kpi():
    html = """<!doctype html><html><head><style>
    body { font-family: "Microsoft YaHei", "微软雅黑"; }
    </style></head><body data-preset="Kingdee">
    <section class="slide" data-role="cover">
      <h1 data-cover-field="title">年度经营大会</h1>
      <p data-cover-field="date_location">深圳 | 2026.07</p>
    </section></body></html>"""

    assert validate_brand_html(html).ok


def test_renderer_verifies_asset_digests_before_embedding(monkeypatch):
    class TamperedManifest:
        assets = {"homepage": object()}

        def verify_all(self):
            return AssetValidationReport(
                (AssetIssue("asset_digest_mismatch", "tampered", "homepage"),)
            )

        def data_url(self, key: str) -> str:
            return "data:image/png;base64,AA=="

    monkeypatch.setattr(
        "kingdee_slide.renderer.html.load_asset_manifest",
        lambda _: TamperedManifest(),
    )

    deck = KingdeeDeck(
        deck_id="asset-digest",
        scenario="standard",
        metadata={"title": "年度汇报"},
        slides=(
            Slide(id="slide-cover", role="cover", title="年度汇报"),
            Slide(id="slide-closing", role="closing", title="谢谢"),
        ),
    )

    try:
        render_deck(validate_deck_or_raise(deck, scenario=STANDARD_SCENARIO))
    except AssetManifestError as exc:
        assert "asset_digest_mismatch" in str(exc)
    else:
        raise AssertionError("tampered asset manifest was rendered")


def test_malformed_sparse_two_column_page_triggers_meaningful_occupancy_gate(tmp_path: Path):
    source = tmp_path / "input.yaml"
    output = tmp_path / "deck.html"
    write_input(
        source,
        standard_input(
            layout="two-column",
            components=[
                {
                    "kind": "bullet-list",
                    "data": {"items": [{"text": "一项很短的内容"}]},
                }
            ],
        ),
    )
    generated = generate_file(
        "standard",
        source,
        output,
        browser_runner=lambda _: ValidationReport(),
    )
    assert generated.ok
    output.write_text(
        output.read_text(encoding="utf-8").replace(
            'data-layout="wide"', 'data-layout="two-column"'
        ),
        encoding="utf-8",
    )

    result = run_browser_qa(output, viewports=[(1280, 720)])

    assert not result.ok
    assert "occupancy_underuse" in result.report.codes
    assert "empty_grid_slot" in result.report.codes


def test_browser_checks_title_floor_computed_font_and_first_slide_role(tmp_path: Path):
    source = tmp_path / "input.yaml"
    output = tmp_path / "deck.html"
    write_input(source, standard_input())
    assert generate_file(
        "standard", source, output, browser_runner=lambda _: ValidationReport()
    ).ok
    output.write_text(
        output.read_text(encoding="utf-8")
        .replace('data-role="cover"', 'data-role="hero"', 1)
        .replace(
            "</style>",
            ".page-title{font-size:20px!important} body{font-family:Arial!important}</style>",
            1,
        ),
        encoding="utf-8",
    )

    result = run_browser_qa(output, viewports=[(1280, 720)])

    assert not result.ok
    assert "cover_role_identity" in result.report.codes
    assert "title_type_floor" in result.report.codes
    assert "font_stack_order" in result.report.codes


def test_browser_runtime_save_is_verified_at_every_requested_viewport(tmp_path: Path):
    source = tmp_path / "input.yaml"
    output = tmp_path / "deck.html"
    validation_path = tmp_path / "validation.json"
    write_input(source, standard_input())
    assert generate_file(
        "standard",
        source,
        output,
        report_path=validation_path,
        browser_runner=lambda _: ValidationReport(),
    ).ok

    result = run_browser_qa(
        output,
        viewports=[(1280, 720), (390, 844)],
        work_dir=tmp_path / "browser",
    )

    assert result.ok, result.report.to_dict()
    artifact_sha = hashlib.sha256(output.read_bytes()).hexdigest()
    validation_payload = json.loads(validation_path.read_text(encoding="utf-8"))
    browser_payload = json.loads(
        (tmp_path / "browser/browser-qa.json").read_text(encoding="utf-8")
    )
    for payload in (validation_payload, browser_payload):
        assert payload["evidence"]["artifact_sha256"] == artifact_sha
        assert payload["evidence"]["scenario"] == "standard"
        assert payload["evidence"]["deck_id"]
        assert len(payload["evidence"]["git_commit"]) == 40
    assert len(result.viewports) == 2
    for viewport in result.viewports:
        runtime = viewport.runtime
        assert all(runtime.to_dict().values())
        assert runtime.save_button
        assert runtime.save_shortcut
        assert runtime.saved_file_reopens
        assert runtime.saved_file_clean


def test_visible_shared_shell_overlapping_footer_is_fatal(tmp_path: Path):
    source = tmp_path / "input.yaml"
    output = tmp_path / "deck.html"
    write_input(source, standard_input())
    assert generate_file(
        "standard", source, output, browser_runner=lambda _: ValidationReport()
    ).ok
    output.write_text(
        output.read_text(encoding="utf-8").replace(
            "</style>",
            ".nav-dots{left:68px!important;right:auto!important;bottom:18px!important;transform:none!important}</style>",
            1,
        ),
        encoding="utf-8",
    )

    result = run_browser_qa(output, viewports=[(1280, 720)])

    assert not result.ok
    issue = next(
        issue
        for issue in result.report.issues
        if issue.code == "runtime_control_overlap"
        and ".nav-dots" in issue.details.get("selectors", ())
        and any(
            ".page-footer" in selector
            for selector in issue.details.get("selectors", ())
        )
    )
    assert issue.details["viewport"] == "1280x720"
    assert ".nav-dots" in issue.details["selectors"]
    assert any(".page-footer" in selector for selector in issue.details["selectors"])
    assert set(issue.details["rects"]) == {"left", "right"}
    assert issue.details["overlap"]["width"] > 2
    assert issue.details["overlap"]["height"] > 2


def test_pipeline_retries_declared_layout_without_changing_fact_text(tmp_path: Path):
    source = tmp_path / "input.yaml"
    output = tmp_path / "deck.html"
    write_input(
        source,
        standard_input(
            layout="wide",
            components=[
                {"kind": "statement", "data": {"text": "事实甲"}},
                {"kind": "statement", "data": {"text": "事实乙"}},
            ],
        ),
    )
    attempts: list[str] = []

    def retry_once(path: Path) -> ValidationReport:
        html = path.read_text(encoding="utf-8")
        attempts.append(html)
        if len(attempts) == 1:
            return ValidationReport(
                (Issue("browser_overflow", "force retry", slide_id="slide-03"),)
            )
        return ValidationReport()

    result = generate_file("standard", source, output, browser_runner=retry_once)

    assert result.ok, result.report.to_dict()
    assert len(attempts) == 2
    assert 'data-layout="wide"' in attempts[0]
    assert 'data-layout="two-column"' in attempts[1]
    for fact in ("事实甲", "事实乙"):
        assert BeautifulSoup(attempts[0], "html.parser").get_text().count(fact) == 1
        assert BeautifulSoup(attempts[1], "html.parser").get_text().count(fact) == 1
    assert "layout_retry_applied" in result.report.codes


def test_pipeline_splits_single_metrics_component_on_geometry_and_paint_overflow(
    tmp_path: Path,
):
    source = tmp_path / "input.yaml"
    output = tmp_path / "deck.html"
    write_input(
        source,
        standard_input(
            components=[
                {
                    "kind": "metrics",
                    "data": {
                        "items": [
                            {"label": f"指标 {index}", "value": f"{index}万元"}
                            for index in range(1, 7)
                        ]
                    },
                }
            ],
        ),
    )
    attempts = 0

    def wrap_once(_: Path) -> ValidationReport:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return ValidationReport(
                (
                    Issue("browser_overflow", "force metric split", slide_id="slide-03"),
                    Issue(
                        "text_paint_overflow",
                        "force metric paint overflow",
                        slide_id="slide-03",
                    ),
                )
            )
        return ValidationReport()

    result = generate_file("standard", source, output, browser_runner=wrap_once)

    assert result.ok, result.report.to_dict()
    assert attempts == 2
    assert result.deck is not None
    content = [slide for slide in result.deck.slides if slide.role == "content"]
    assert [len(slide.components[0].data["items"]) for slide in content] == [3, 3]
    assert [slide.id for slide in content] == ["slide-03", "slide-03-retry-02"]
    assert [slide.title for slide in content] == ["聚焦客户价值", "聚焦客户价值（续）"]


def test_pipeline_splits_single_table_component_only_after_browser_overflow(
    tmp_path: Path,
):
    source = tmp_path / "input.yaml"
    output = tmp_path / "deck.html"
    rows = [[f"伙伴 {index}", f"{index * 10}万元"] for index in range(1, 9)]
    write_input(
        source,
        standard_input(
            components=[
                {
                    "kind": "simple-table",
                    "data": {"columns": ["伙伴", "金额"], "rows": rows},
                    "source_refs": [],
                }
            ],
        ),
    )
    attempts = 0

    def overflow_once(path: Path) -> ValidationReport:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            soup = BeautifulSoup(path.read_text(encoding="utf-8"), "html.parser")
            assert len(soup.select('[data-role="content"]')) == 1
            return ValidationReport(
                (Issue("browser_overflow", "force table split", slide_id="slide-03"),)
            )
        return ValidationReport()

    result = generate_file("standard", source, output, browser_runner=overflow_once)

    assert result.ok, result.report.to_dict()
    assert attempts == 2
    assert result.deck is not None
    content = [slide for slide in result.deck.slides if slide.role == "content"]
    assert [len(slide.components[0].data["rows"]) for slide in content] == [4, 4]
    assert all(
        slide.components[0].data["columns"] == ["伙伴", "金额"]
        for slide in content
    )
    assert [slide.title for slide in content] == ["聚焦客户价值", "聚焦客户价值（续）"]


def test_retry_validation_failure_returns_a_report_instead_of_raising(
    tmp_path: Path,
    monkeypatch,
):
    source = tmp_path / "input.yaml"
    output = tmp_path / "deck.html"
    write_input(
        source,
        standard_input(
            layout="wide",
            components=[
                {"kind": "statement", "data": {"text": "事实甲"}},
                {"kind": "statement", "data": {"text": "事实乙"}},
            ],
        ),
    )
    original_validate = validate_deck_or_raise
    calls = 0

    def fail_retry_validation(*args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise ValueError("retry policy rejected the mutated layout")
        return original_validate(*args, **kwargs)

    monkeypatch.setattr(
        "kingdee_slide.pipeline.validate_deck_or_raise",
        fail_retry_validation,
    )

    result = generate_file(
        "standard",
        source,
        output,
        browser_runner=lambda _: ValidationReport(
            (Issue("browser_overflow", "force retry", slide_id="slide-03"),)
        ),
    )

    assert not result.ok
    assert "generation_contract_error" in result.report.codes
    assert not output.exists()


def test_pipeline_geometry_retry_is_bounded_to_three_rounds(tmp_path: Path):
    source = tmp_path / "input.yaml"
    output = tmp_path / "deck.html"
    output.write_text("LAST SUCCESSFUL HTML", encoding="utf-8")
    write_input(
        source,
        standard_input(
            layout="wide",
            components=[
                {"kind": "statement", "data": {"text": "事实甲"}},
                {"kind": "statement", "data": {"text": "事实乙"}},
            ],
        ),
    )
    attempts = 0

    def always_fail(_: Path) -> ValidationReport:
        nonlocal attempts
        attempts += 1
        return ValidationReport(
            (Issue("browser_overflow", "force retry", slide_id="slide-03"),)
        )

    result = generate_file("standard", source, output, browser_runner=always_fail)

    assert not result.ok
    assert attempts == 4
    assert output.read_text(encoding="utf-8") == "LAST SUCCESSFUL HTML"
    assert result.deck is not None
    assert json.dumps(result.deck.to_dict(), ensure_ascii=False).count("事实甲") == 1


def test_structured_pipeline_returns_terminal_code_after_collection_split(
    tmp_path: Path,
):
    source = tmp_path / "input.yaml"
    output = tmp_path / "deck.html"
    output.write_text("LAST SUCCESSFUL HTML", encoding="utf-8")
    write_input(source, structured_retry_input())
    attempts = 0

    def split_then_retarget(_: Path) -> ValidationReport:
        nonlocal attempts
        attempts += 1
        target = (
            "slide-metrics"
            if attempts == 1
            else "slide-metrics.retry-r01-p02"
        )
        return ValidationReport(
            (
                Issue(
                    "browser_overflow",
                    "force structured collection retry",
                    slide_id=target,
                ),
            )
        )

    result = generate_file(
        "standard",
        source,
        output,
        browser_runner=split_then_retarget,
    )

    assert not result.ok
    assert attempts == 2
    assert result.report.fatal[0].code == "structured_retry_after_split"
    assert output.read_text(encoding="utf-8") == "LAST SUCCESSFUL HTML"
    assert result.deck is not None
    assert ".retry-r01-p02.retry-" not in json.dumps(
        result.deck.to_dict(),
        ensure_ascii=False,
    )


def test_structured_pipeline_reports_closed_family_at_bounded_round(
    tmp_path: Path,
):
    source = tmp_path / "input.yaml"
    output = tmp_path / "deck.html"
    output.write_text("LAST SUCCESSFUL HTML", encoding="utf-8")
    write_input(source, structured_retry_input())
    attempts = 0
    attempted_html: list[str] = []

    def overflow_through_split(path: Path) -> ValidationReport:
        nonlocal attempts
        attempts += 1
        attempted_html.append(path.read_text(encoding="utf-8"))
        target = (
            "slide-actions"
            if attempts <= 3
            else "slide-actions.retry-r03-p02"
        )
        issues = [
            Issue(
                "browser_overflow",
                "force bounded structured retry",
                slide_id=target,
            )
        ]
        if attempts % 2 == 0:
            issues.insert(
                0,
                Issue(
                    "text_paint_overflow",
                    "same target in reverse issue order",
                    slide_id=target,
                ),
            )
        return ValidationReport(tuple(issues))

    result = generate_file(
        "standard",
        source,
        output,
        browser_runner=overflow_through_split,
    )

    assert not result.ok
    assert attempts == 4
    assert result.report.fatal[0].code == "structured_retry_after_split"
    assert output.read_text(encoding="utf-8") == "LAST SUCCESSFUL HTML"
    assert result.deck is not None
    snapshot = json.dumps(
        result.deck.to_dict(),
        ensure_ascii=False,
        sort_keys=True,
    )
    assert ".retry-r03-p02" in snapshot
    assert ".retry-r03-p02.retry-" not in snapshot
    assert attempted_html[3] == render_deck(
        validate_deck_or_raise(
            result.deck,
            scenario=STANDARD_SCENARIO,
        )
    )


def test_meeting_structured_pipeline_accepts_layout_only_retry(
    tmp_path: Path,
):
    source = tmp_path / "meeting.json"
    output = tmp_path / "meeting.html"
    source.write_text(
        (
            ROOT / "tests/fixtures/meeting-identity-v1.json"
        ).read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    calls = 0

    def retry_once(_: Path) -> ValidationReport:
        nonlocal calls
        calls += 1
        if calls == 1:
            return ValidationReport(
                (
                    Issue(
                        "occupancy_underuse",
                        "force meeting structured layout retry",
                        slide_id="topic-growth",
                    ),
                )
            )
        return ValidationReport()

    result = generate_file(
        "meeting-report",
        source,
        output,
        browser_runner=retry_once,
    )

    assert result.ok, result.report.to_dict()
    assert calls == 2
    assert output.is_file()


def test_strict_structured_pipeline_accepts_identity_preserving_split(
    tmp_path: Path,
):
    source = tmp_path / "input.yaml"
    output = tmp_path / "deck.html"
    write_input(source, strict_structured_metrics_input())
    calls = 0

    def split_once(_: Path) -> ValidationReport:
        nonlocal calls
        calls += 1
        if calls == 1:
            return ValidationReport(
                (
                    Issue(
                        "browser_overflow",
                        "force structured metrics split",
                        slide_id="slide-metrics",
                    ),
                )
            )
        return ValidationReport()

    result = generate_file(
        "standard",
        source,
        output,
        strict=True,
        browser_runner=split_once,
    )

    assert result.ok, result.report.to_dict()
    assert calls == 2
    assert output.is_file()
    assert "strict_retry_source_mapping_changed" not in result.report.codes


def test_meeting_structured_retry_rejects_forged_derived_deck(
    tmp_path: Path,
    monkeypatch,
):
    source = tmp_path / "meeting.json"
    output = tmp_path / "meeting.html"
    output.write_text("LAST SUCCESSFUL HTML", encoding="utf-8")
    source.write_text(
        (
            ROOT / "tests/fixtures/meeting-identity-v1.json"
        ).read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    original_retry_layout = pipeline._retry_layout

    def forged_retry_layout(deck, targets, round_number):
        retried = original_retry_layout(deck, targets, round_number)
        assert retried is not None
        injected = Slide(
            id="injected-content",
            semantic_key="sem.injected-content",
            role="content",
            title="未授权内容",
            layout="wide",
            components=(
                Component(
                    id="cmp.injected-content",
                    kind="statement",
                    data={"text": "未授权事实"},
                ),
            ),
        )
        return replace(
            retried,
            source_trace=(
                replace(
                    retried.source_trace[0],
                    source_excerpt="FORGED SOURCE CORPUS",
                ),
                *retried.source_trace[1:],
            ),
            slides=(
                *retried.slides[:-1],
                injected,
                retried.slides[-1],
            ),
        )

    monkeypatch.setattr(
        pipeline,
        "_retry_layout",
        forged_retry_layout,
    )
    calls = 0

    def retry_once(_: Path) -> ValidationReport:
        nonlocal calls
        calls += 1
        if calls == 1:
            return ValidationReport(
                (
                    Issue(
                        "occupancy_underuse",
                        "force meeting structured layout retry",
                        slide_id="topic-growth",
                    ),
                )
            )
        return ValidationReport()

    result = generate_file(
        "meeting-report",
        source,
        output,
        browser_runner=retry_once,
    )

    assert not result.ok
    assert calls == 1
    assert "generation_contract_error" in result.report.codes
    assert output.read_text(encoding="utf-8") == "LAST SUCCESSFUL HTML"


def test_meeting_structured_global_layout_retry_skips_unfragmented_detail(
    tmp_path: Path,
):
    source = tmp_path / "meeting.json"
    output = tmp_path / "meeting.html"
    source.write_text(
        (
            ROOT / "tests/fixtures/meeting-identity-v1.json"
        ).read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    calls = 0

    def retry_once(_: Path) -> ValidationReport:
        nonlocal calls
        calls += 1
        if calls == 1:
            return ValidationReport(
                (
                    Issue(
                        "occupancy_underuse",
                        "force global meeting layout retry",
                    ),
                )
            )
        return ValidationReport()

    result = generate_file(
        "meeting-report",
        source,
        output,
        browser_runner=retry_once,
    )

    assert result.ok, result.report.to_dict()
    assert calls == 2
    assert output.is_file()
