from __future__ import annotations

from pathlib import Path

import pytest

from kingdee_slide.pipeline import generate_file
from kingdee_slide.validation.browser import (
    DEFAULT_VIEWPORTS,
    BrowserQAReport,
    run_browser_qa,
)


ROOT = Path(__file__).resolve().parents[1]


class AcceptanceBrowserRunner:
    def __init__(self, work_dir: Path) -> None:
        self.work_dir = work_dir
        self.report: BrowserQAReport | None = None

    def __call__(self, artifact: Path):
        self.report = run_browser_qa(artifact, work_dir=self.work_dir)
        return self.report


@pytest.mark.parametrize(
    ("scenario", "example"),
    (
        ("standard", "standard-midyear-report.yaml"),
        ("meeting-report", "midyear-group-report-acceptance.yaml"),
    ),
)
def test_shipped_examples_pass_strict_four_viewport_acceptance(
    tmp_path: Path,
    scenario: str,
    example: str,
):
    output = tmp_path / f"{scenario}.html"
    runner = AcceptanceBrowserRunner(tmp_path / f"{scenario}-screenshots")

    result = generate_file(
        scenario,
        ROOT / "examples" / example,
        output,
        strict=True,
        browser_runner=runner,
    )

    assert result.ok, result.report.to_dict()
    assert output.is_file()
    assert result.deck is not None
    assert result.deck.source_trace
    assert all(trace.verified and not trace.missing for trace in result.deck.source_trace)
    assert not result.deck.slides[0].components
    assert not result.deck.slides[-1].components

    browser = runner.report
    assert browser is not None
    assert browser.ok, browser.report.to_dict()
    assert tuple((item.width, item.height) for item in browser.viewports) == DEFAULT_VIEWPORTS
    assert all(browser.runtime.to_dict().values())
    assert len(browser.screenshots) == len(browser.viewports) * len(result.deck.slides)
    for viewport in browser.viewports:
        assert all(viewport.runtime.to_dict().values())
        for slide in viewport.slides:
            assert slide.title_line_count <= 2
            assert slide.computed_font_family.startswith('"Microsoft YaHei"')
            assert not slide.overflow
            assert not slide.overlap
            assert not slide.safe_area_violation
            assert slide.framed_in_viewport
            assert slide.nonblank_pixels
            assert slide.empty_grid_slots == 0
            assert all(size >= 18 for size in slide.body_font_sizes)
            if slide.role == "cover":
                assert not slide.component_roles
            if slide.role == "content":
                assert slide.occupancy >= browser.occupancy_threshold

    content_slides = [slide for slide in result.deck.slides if slide.role == "content"]
    assert content_slides
    if scenario == "standard":
        assert all(
            slide.layout == "wide" for slide in content_slides
            if len(slide.components) == 1
        )
        assert len(
            {
                tuple(component.kind for component in slide.components)
                for slide in content_slides
            }
        ) >= 3
    else:
        assert {f"slide-topic-{index:02d}" for index in range(1, 4)}.issubset(
            {slide.id for slide in content_slides}
        )
        assert not any(slide.id.startswith("slide-detail-") for slide in content_slides)
