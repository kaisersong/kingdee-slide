from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import yaml
from bs4 import BeautifulSoup

from kingdee_slide.delivery import verify_delivery_bundle
from kingdee_slide.validation.browser import BrowserRuntimeResult
from kingdee_slide.validation.issues import Issue, ValidationReport

from test_standard_quality_closure import _complete_standard_input


VIEWPORTS = ((1280, 720), (1440, 900), (1920, 1080), (390, 844))


class FakeBrowserReport:
    def __init__(
        self,
        *,
        report: ValidationReport,
        payload: dict[str, Any],
    ) -> None:
        self.report = report
        self.validation_report = report
        self._payload = payload

    @property
    def ok(self) -> bool:
        return self.report.ok

    def to_dict(self) -> dict[str, Any]:
        return dict(self._payload)


def _write_release_input(tmp_path: Path) -> tuple[Path, Path]:
    old_source = tmp_path / "old-rendered-source.html"
    old_source.write_text(
        "<!doctype html><html><body>用户旧版已渲染材料</body></html>",
        encoding="utf-8",
    )
    raw = _complete_standard_input()
    raw["source_registry"][0]["file_name"] = old_source.name
    raw["source_registry"][0]["sha256"] = hashlib.sha256(
        old_source.read_bytes()
    ).hexdigest()
    source = tmp_path / "input.yaml"
    source.write_text(
        yaml.safe_dump(raw, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    return source, old_source


def _fake_browser(
    artifact: Path,
    *,
    work_dir: Path,
    report_path: Path,
    fatal: bool = False,
) -> FakeBrowserReport:
    work_dir.mkdir(parents=True, exist_ok=True)
    artifact_sha256 = hashlib.sha256(artifact.read_bytes()).hexdigest()
    slide_ids = tuple(
        slide["id"]
        for slide in BeautifulSoup(
            artifact.read_text(encoding="utf-8"), "html.parser"
        ).select("section.slide[id]")
    )
    runtime = {
        key: True
        for key in BrowserRuntimeResult().to_dict()
    }
    screenshots: list[str] = []
    viewports: list[dict[str, Any]] = []
    for width, height in VIEWPORTS:
        for index in range(1, len(slide_ids) + 1):
            screenshot = work_dir / f"{width}x{height}-slide-{index:02d}.png"
            screenshot.write_bytes(f"png:{width}x{height}:{index}".encode())
            screenshots.append(str(screenshot))
        viewports.append(
            {
                "width": width,
                "height": height,
                "runtime": dict(runtime),
                "slides": [{"slide_id": slide_id} for slide_id in slide_ids],
            }
        )
    report = (
        ValidationReport((Issue("browser_overflow", "simulated overflow"),))
        if fatal
        else ValidationReport()
    )
    payload = {
        **report.to_dict(),
        "origin": artifact.as_uri(),
        "runtime": runtime,
        "viewports": viewports,
        "screenshots": screenshots,
        "evidence": {"artifact_sha256": artifact_sha256},
    }
    report_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return FakeBrowserReport(report=report, payload=payload)


def test_release_orchestrator_installs_only_after_complete_evidence(
    tmp_path: Path,
) -> None:
    from kingdee_slide.release import generate_release

    source, _ = _write_release_input(tmp_path)
    output = tmp_path / "published" / "deck.html"

    result = generate_release(
        "standard",
        source,
        output,
        browser_qa_runner=_fake_browser,
    )

    assert result.ok, result.report.to_dict()
    assert result.output_path == output
    assert result.manifest_path is not None
    assert result.browser_report is not None
    assert len(result.browser_report["viewports"]) == 4
    verified = verify_delivery_bundle(output)
    assert verified.ok, verified.report.to_dict()
    manifest = json.loads(result.manifest_path.read_text(encoding="utf-8"))
    assert manifest["run_id"]
    assert manifest["artifact_sha256"] == hashlib.sha256(
        output.read_bytes()
    ).hexdigest()


def test_release_browser_failure_preserves_previous_output_and_evidence(
    tmp_path: Path,
) -> None:
    from kingdee_slide.release import generate_release

    source, _ = _write_release_input(tmp_path)
    output = tmp_path / "published" / "deck.html"
    output.parent.mkdir(parents=True)
    output.write_text("previous-known-good", encoding="utf-8")

    def failing_browser(
        artifact: Path,
        *,
        work_dir: Path,
        report_path: Path,
    ) -> FakeBrowserReport:
        return _fake_browser(
            artifact,
            work_dir=work_dir,
            report_path=report_path,
            fatal=True,
        )

    result = generate_release(
        "standard",
        source,
        output,
        browser_qa_runner=failing_browser,
    )

    assert not result.ok
    assert output.read_text(encoding="utf-8") == "previous-known-good"
    assert not (output.parent / "deck.evidence").exists()


def test_meeting_release_uses_structured_input_as_source_snapshot(
    tmp_path: Path,
) -> None:
    from kingdee_slide.release import _source_paths_from_input

    source = tmp_path / "meeting.yaml"
    source.write_text(
        "meeting:\n  title: 中期经营大会\nreport:\n  summary: 形成共识\n",
        encoding="utf-8",
    )

    assert _source_paths_from_input(
        source,
        None,
        scenario_id="meeting-report",
    ) == {"meeting-input": source}
