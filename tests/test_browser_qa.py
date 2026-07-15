from __future__ import annotations

import json
from pathlib import Path

import pytest

from kingdee_slide.pipeline import generate_file
from kingdee_slide.validation.browser import browser_available, run_browser_qa

from test_pipeline import passing_browser_runner, write_standard_input


@pytest.fixture(scope="module")
def browser_result(tmp_path_factory):
    work = tmp_path_factory.mktemp("browser-qa")
    source = work / "standard.yaml"
    output = work / "standard.html"
    write_standard_input(source)
    generated = generate_file(
        "standard", source, output, browser_runner=passing_browser_runner
    )
    assert generated.ok, generated.report.to_dict()
    result = run_browser_qa(
        output,
        viewports=[(1280, 720), (390, 844)],
        work_dir=work / "artifacts",
        report_path=work / "artifacts/browser.json",
    )
    return result


def test_chromium_is_available_without_skip():
    available, detail = browser_available()

    assert available, detail


def test_browser_qa_checks_cover_type_floor_overflow_and_titles(browser_result):
    assert browser_result.ok, browser_result.report.to_dict()
    assert len(browser_result.viewports) == 2
    for viewport in browser_result.viewports:
        cover = viewport.slides[0]
        content = next(slide for slide in viewport.slides if slide.role == "content")
        assert cover.role == "cover"
        assert cover.component_roles == ()
        assert cover.title_line_count <= 2
        assert content.title_line_count <= 2
        assert min(content.body_font_sizes) >= 18
        assert not content.overflow
        assert not content.overlap
        assert content.framed_in_viewport
        assert content.title_balanced
        assert content.occupancy >= browser_result.occupancy_threshold
        assert content.empty_grid_slots == 0


def test_browser_qa_saves_nonblank_screenshots_and_json(browser_result):
    assert browser_result.screenshots
    assert all(Path(path).is_file() for path in browser_result.screenshots)
    assert all(slide.nonblank_pixels for viewport in browser_result.viewports for slide in viewport.slides)
    report_path = Path(browser_result.report_path)
    payload = json.loads(report_path.read_text(encoding="utf-8"))

    assert payload["ok"] is True
    assert payload["origin"].startswith("file://")
    assert len(payload["viewports"]) == 2
    assert payload["runtime"]["wheel_navigation"] is True
    assert payload["runtime"]["touch_navigation"] is True
    assert payload["runtime"]["controls_discoverable"] is True
    assert payload["runtime"]["cover_motion_contained"] is True
    assert payload["runtime"]["editing_input_guard"] is True


def test_intentionally_underused_content_is_rejected(tmp_path):
    source = tmp_path / "standard.yaml"
    output = tmp_path / "underused.html"
    write_standard_input(source)
    generated = generate_file(
        "standard", source, output, browser_runner=passing_browser_runner
    )
    assert generated.ok
    output.write_text(
        output.read_text(encoding="utf-8").replace(
            "</style>",
            ".content-area .component { width: 280px; justify-self: start; }"
            ".content .brand-logo { left: 100px !important; right: auto !important; }</style>",
            1,
        ),
        encoding="utf-8",
    )

    result = run_browser_qa(output, viewports=[(1280, 720)])

    assert not result.ok
    assert "occupancy_underuse" in result.report.codes
    assert "element_overlap" in result.report.codes


def test_browser_qa_checks_interactive_target_guard_without_global_editing(tmp_path):
    source = tmp_path / "standard.yaml"
    output = tmp_path / "unguarded.html"
    write_standard_input(source)
    generated = generate_file(
        "standard", source, output, browser_runner=passing_browser_runner
    )
    assert generated.ok
    output.write_text(
        output.read_text(encoding="utf-8").replace(
            "document.body.classList.contains('editing') || isInteractiveTarget(event.target)",
            "document.body.classList.contains('editing')",
            1,
        ),
        encoding="utf-8",
    )

    result = run_browser_qa(output, viewports=[(1280, 720)])

    assert not result.ok
    assert "runtime_editing_input_guard" in result.report.codes


def test_browser_qa_reports_missing_artifact_without_throwing(tmp_path):
    result = run_browser_qa(tmp_path / "missing.html")

    assert not result.ok
    assert result.report.codes == ("artifact_missing",)
