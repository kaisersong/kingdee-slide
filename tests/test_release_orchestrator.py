from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path
from typing import Any

import pytest
import yaml
from bs4 import BeautifulSoup

from kingdee_slide.delivery import verify_delivery_bundle
from kingdee_slide.media import validate_media_package
from kingdee_slide.validation.browser import BrowserRuntimeResult
from kingdee_slide.validation.issues import Issue, ValidationReport

from test_standard_quality_closure import _complete_standard_input


VIEWPORTS = ((1280, 720), (1440, 900), (1920, 1080), (390, 844))
ROOT = Path(__file__).resolve().parents[1]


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


def _write_two_video_release_input(
    tmp_path: Path,
    video_names: tuple[str, str],
    video_payloads: tuple[bytes, bytes],
) -> Path:
    for name, payload in zip(
        video_names,
        video_payloads,
        strict=True,
    ):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload)
    old_source = tmp_path / "old-rendered-source.html"
    old_source.write_text(
        "<!doctype html><html><body>用户旧版已渲染材料</body></html>",
        encoding="utf-8",
    )
    raw = _complete_standard_input(content_count=2)
    raw["source_registry"][0]["file_name"] = old_source.name
    raw["source_registry"][0]["sha256"] = hashlib.sha256(
        old_source.read_bytes()
    ).hexdigest()
    for index, video_name in enumerate(video_names):
        slide = raw["sections"][0]["slides"][index]
        body_trace_id = f"trace-body-{index + 1:02d}"
        media_trace_id = f"trace-media-{index + 1:02d}"
        alt = f"产品演示 {index + 1}"
        slide["components"][0] = {
            "kind": "video",
            "data": {"file": video_name, "alt": alt},
            "source_refs": [body_trace_id, media_trace_id],
        }
        slide["source_refs"].append(media_trace_id)
        slide["intent"]["evidence_refs"].append(media_trace_id)
        body_trace = next(
            trace
            for trace in raw["source_trace"]
            if trace["id"] == body_trace_id
        )
        body_trace["field_path"] = (
            f"sections[0].slides[{index}].components[0].data.alt"
        )
        body_trace["field_pointer"] = (
            f"/sections/0/slides/{index}/components/0/data/alt"
        )
        body_trace["source_excerpt"] = alt
        media_trace = dict(body_trace)
        media_trace.update(
            {
                "id": media_trace_id,
                "field_path": (
                    f"sections[0].slides[{index}].components[0].data.src"
                ),
                "field_pointer": (
                    f"/sections/0/slides/{index}/components/0/data/src"
                ),
                "source_excerpt": video_name,
            }
        )
        raw["source_trace"].append(media_trace)
    source = tmp_path / "input.yaml"
    source.write_text(
        yaml.safe_dump(raw, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    return source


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
                "slides": [
                    {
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
                            for state in (
                                "normal",
                                "editing",
                                "presenting",
                            )
                        ],
                    }
                    for slide_id in slide_ids
                ],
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


def test_release_accepts_safe_relative_registry_file_name(
    tmp_path: Path,
) -> None:
    from kingdee_slide.release import generate_release

    source = ROOT / "examples" / "standard-midyear-report.yaml"
    raw = yaml.safe_load(source.read_text(encoding="utf-8"))
    declared_name = raw["source_registry"][0]["file_name"]
    output = tmp_path / "published" / "deck.html"

    result = generate_release(
        "standard",
        source,
        output,
        browser_qa_runner=_fake_browser,
    )

    assert result.ok, result.report.to_dict()
    assert result.manifest_path is not None
    manifest = json.loads(result.manifest_path.read_text(encoding="utf-8"))
    assert manifest["sources"][0]["file_name"] == declared_name
    assert verify_delivery_bundle(output).ok


@pytest.mark.parametrize(
    "file_name",
    (
        "/absolute/source.md",
        "C:/absolute/source.md",
        "../source.md",
        "sources/../source.md",
        "sources/./source.md",
        "sources//source.md",
        "./source.md",
        "sources\\..\\source.md",
        "~/source.md",
    ),
)
def test_release_rejects_unsafe_registry_file_name_even_with_explicit_source(
    tmp_path: Path,
    file_name: str,
) -> None:
    from kingdee_slide.release import _source_paths_from_input

    source, registered = _write_release_input(tmp_path)
    raw = yaml.safe_load(source.read_text(encoding="utf-8"))
    raw["source_registry"][0]["file_name"] = file_name
    source.write_text(
        yaml.safe_dump(raw, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="safe relative"):
        _source_paths_from_input(
            source,
            {"old-html": registered},
            scenario_id="standard",
        )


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


def test_meeting_release_keeps_input_snapshot_with_explicit_extra_sources(
    tmp_path: Path,
) -> None:
    from kingdee_slide.release import _source_paths_from_input

    source = tmp_path / "meeting.yaml"
    source.write_text(
        "meeting:\n  title: 中期经营大会\nreport:\n  summary: 形成共识\n",
        encoding="utf-8",
    )
    supplement = tmp_path / "supplement.md"
    supplement.write_text("补充材料", encoding="utf-8")

    assert _source_paths_from_input(
        source,
        {"supplement": supplement},
        scenario_id="meeting-report",
    ) == {
        "meeting-input": source,
        "supplement": supplement,
    }
    with pytest.raises(ValueError, match="meeting-input"):
        _source_paths_from_input(
            source,
            {"meeting-input": supplement},
            scenario_id="meeting-report",
        )


def test_explicit_source_paths_must_match_registry_ids_and_hashes(
    tmp_path: Path,
) -> None:
    from kingdee_slide.release import _source_paths_from_input

    source, registered = _write_release_input(tmp_path)
    replacement = tmp_path / "replacement.html"
    replacement.write_text("different source bytes", encoding="utf-8")

    with pytest.raises(ValueError, match="source ids"):
        _source_paths_from_input(
            source,
            {"unregistered": registered},
            scenario_id="standard",
        )
    with pytest.raises(ValueError, match="hash mismatch"):
        _source_paths_from_input(
            source,
            {"old-html": replacement},
            scenario_id="standard",
        )
    relocated = tmp_path / "relocated-source.html"
    shutil.copy2(registered, relocated)
    assert _source_paths_from_input(
        source,
        {"old-html": relocated},
        scenario_id="standard",
    ) == {"old-html": relocated}


def test_repeated_release_of_same_artifact_is_idempotent(
    tmp_path: Path,
) -> None:
    from kingdee_slide.release import generate_release

    source, _ = _write_release_input(tmp_path)
    output = tmp_path / "published" / "deck.html"

    first = generate_release(
        "standard",
        source,
        output,
        browser_qa_runner=_fake_browser,
    )
    first_bytes = output.read_bytes()
    assert first.manifest_path is not None
    first_manifest_bytes = first.manifest_path.read_bytes()
    second = generate_release(
        "standard",
        source,
        output,
        browser_qa_runner=_fake_browser,
    )

    assert first.ok, first.report.to_dict()
    assert second.ok, second.report.to_dict()
    assert output.read_bytes() == first_bytes
    assert second.manifest_path == first.manifest_path
    assert first.manifest_path.read_bytes() == first_manifest_bytes
    assert verify_delivery_bundle(output).ok

    output.unlink()
    recovered = generate_release(
        "standard",
        source,
        output,
        browser_qa_runner=_fake_browser,
    )
    assert recovered.ok, recovered.report.to_dict()
    assert output.read_bytes() == first_bytes
    assert first.manifest_path.read_bytes() == first_manifest_bytes
    assert verify_delivery_bundle(output).ok


def test_reused_evidence_result_reports_one_consistent_run(
    tmp_path: Path,
) -> None:
    from kingdee_slide.release import generate_release

    source, _ = _write_release_input(tmp_path)
    output = tmp_path / "published" / "deck.html"
    first = generate_release(
        "standard",
        source,
        output,
        browser_qa_runner=_fake_browser,
        run_id="run-first",
    )
    assert first.ok, first.report.to_dict()

    repeated = generate_release(
        "standard",
        source,
        output,
        browser_qa_runner=_fake_browser,
        run_id="run-second",
    )

    assert repeated.ok, repeated.report.to_dict()
    manifest = json.loads(repeated.manifest_path.read_text(encoding="utf-8"))
    installed_browser = json.loads(
        (
            repeated.manifest_path.parent
            / manifest["reports"]["browser"]["path"]
        ).read_text(encoding="utf-8")
    )
    assert repeated.run_id == manifest["run_id"]
    assert repeated.browser_report["evidence"]["run_id"] == manifest["run_id"]
    assert installed_browser["evidence"]["run_id"] == manifest["run_id"]


def test_release_snapshots_registered_source_before_browser_qa(
    tmp_path: Path,
) -> None:
    from kingdee_slide.release import generate_release

    source, registered = _write_release_input(tmp_path)
    registered_bytes = registered.read_bytes()
    registered_sha256 = hashlib.sha256(registered_bytes).hexdigest()
    output = tmp_path / "published" / "deck.html"

    def mutating_browser(
        artifact: Path,
        *,
        work_dir: Path,
        report_path: Path,
    ) -> FakeBrowserReport:
        result = _fake_browser(
            artifact,
            work_dir=work_dir,
            report_path=report_path,
        )
        registered.write_text(
            "changed after registry validation",
            encoding="utf-8",
        )
        return result

    released = generate_release(
        "standard",
        source,
        output,
        source_paths={"old-html": registered},
        browser_qa_runner=mutating_browser,
    )

    assert released.ok, released.report.to_dict()
    manifest = json.loads(released.manifest_path.read_text(encoding="utf-8"))
    source_entry = next(
        entry
        for entry in manifest["sources"]
        if entry["source_id"] == "old-html"
    )
    evidence_source = released.manifest_path.parent / source_entry["path"]
    assert source_entry["sha256"] == registered_sha256
    assert evidence_source.read_bytes() == registered_bytes


def test_release_generates_from_immutable_input_snapshot(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from kingdee_slide import release

    source, _ = _write_release_input(tmp_path)
    original_input = source.read_bytes()
    mutated_input = yaml.safe_load(original_input)
    mutated_title = "MUTATED LIVE INPUT TITLE"
    mutated_input["metadata"]["title"] = mutated_title
    output = tmp_path / "published" / "deck.html"
    real_snapshot_sources = release._snapshot_sources

    def mutate_after_input_snapshot(
        stage_root: Path,
        sources: dict[str, Path],
        declared_hashes: dict[str, str],
    ) -> dict[str, Path]:
        snapshots = real_snapshot_sources(
            stage_root,
            sources,
            declared_hashes,
        )
        source.write_text(
            yaml.safe_dump(
                mutated_input,
                allow_unicode=True,
                sort_keys=False,
            ),
            encoding="utf-8",
        )
        return snapshots

    def restore_during_browser_qa(
        artifact: Path,
        *,
        work_dir: Path,
        report_path: Path,
    ) -> FakeBrowserReport:
        source.write_bytes(original_input)
        return _fake_browser(
            artifact,
            work_dir=work_dir,
            report_path=report_path,
        )

    monkeypatch.setattr(
        release,
        "_snapshot_sources",
        mutate_after_input_snapshot,
    )

    released = release.generate_release(
        "standard",
        source,
        output,
        browser_qa_runner=restore_during_browser_qa,
    )

    assert released.ok, released.report.to_dict()
    assert mutated_title not in output.read_text(encoding="utf-8")
    manifest = json.loads(released.manifest_path.read_text(encoding="utf-8"))
    evidence_input = released.manifest_path.parent / manifest["input"]["path"]
    assert evidence_input.read_bytes() == original_input


def test_release_installs_and_relocates_external_media_sidecar(
    tmp_path: Path,
) -> None:
    from kingdee_slide.release import generate_release

    source, _ = _write_release_input(tmp_path)
    video = tmp_path / "demo.mp4"
    video.write_bytes(
        b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2mp41media"
    )
    raw = yaml.safe_load(source.read_text(encoding="utf-8"))
    component = raw["sections"][0]["slides"][0]["components"][0]
    component["kind"] = "video"
    component["data"] = {"file": video.name, "alt": "产品演示"}
    raw["source_trace"][1]["field_path"] = (
        "sections[0].slides[0].components[0].data.alt"
    )
    raw["source_trace"][1]["field_pointer"] = (
        "/sections/0/slides/0/components/0/data/alt"
    )
    raw["source_trace"][1]["source_excerpt"] = "产品演示"
    media_trace = dict(raw["source_trace"][1])
    media_trace.update(
        {
            "id": "trace-media-src-01",
            "field_path": "sections[0].slides[0].components[0].data.src",
            "field_pointer": "/sections/0/slides/0/components/0/data/src",
            "source_excerpt": video.name,
            "transform": "copy",
        }
    )
    raw["source_trace"].append(media_trace)
    component["source_refs"] = ["trace-body-01", "trace-media-src-01"]
    source.write_text(
        yaml.safe_dump(raw, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    output = tmp_path / "published" / "deck.html"

    released = generate_release(
        "standard",
        source,
        output,
        browser_qa_runner=_fake_browser,
    )

    assert released.ok, released.report.to_dict()
    sidecar = output.parent / "deck.assets"
    assert sidecar.is_dir()
    assert validate_media_package(
        output,
        output.read_text(encoding="utf-8"),
    ).ok
    manifest = json.loads(released.manifest_path.read_text(encoding="utf-8"))
    assert manifest["media"]
    assert all(len(entry["sha256"]) == 64 for entry in manifest["media"])
    repeated = generate_release(
        "standard",
        source,
        output,
        browser_qa_runner=_fake_browser,
    )
    assert repeated.ok, repeated.report.to_dict()
    assert verify_delivery_bundle(output).ok
    video.unlink()
    assert verify_delivery_bundle(output).ok

    relocated = tmp_path / "relocated"
    relocated.mkdir()
    shutil.copy2(output, relocated / output.name)
    shutil.copytree(sidecar, relocated / sidecar.name)
    shutil.copytree(output.parent / "deck.evidence", relocated / "deck.evidence")
    moved_output = relocated / output.name
    assert validate_media_package(
        moved_output,
        moved_output.read_text(encoding="utf-8"),
    ).ok
    assert verify_delivery_bundle(moved_output).ok


def test_release_preserves_builtin_image_asset_contract(
    tmp_path: Path,
) -> None:
    from kingdee_slide.release import generate_release

    source, _ = _write_release_input(tmp_path)
    raw = yaml.safe_load(source.read_text(encoding="utf-8"))
    component = raw["sections"][0]["slides"][0]["components"][0]
    component["kind"] = "image"
    component["data"] = {"asset": "kingdee-blue"}
    body_trace = next(
        trace
        for trace in raw["source_trace"]
        if trace["id"] == "trace-body-01"
    )
    body_trace["field_path"] = (
        "sections[0].slides[0].components[0].data.asset"
    )
    body_trace["field_pointer"] = (
        "/sections/0/slides/0/components/0/data/asset"
    )
    body_trace["source_excerpt"] = "kingdee-blue"
    source.write_text(
        yaml.safe_dump(raw, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    output = tmp_path / "published" / "deck.html"

    released = generate_release(
        "standard",
        source,
        output,
        browser_qa_runner=_fake_browser,
    )

    assert released.ok, released.report.to_dict()
    assert released.manifest_path is not None
    manifest = json.loads(released.manifest_path.read_text(encoding="utf-8"))
    assert manifest["media"] == []
    assert manifest["media_sources"] == []
    assert verify_delivery_bundle(output).ok


def test_release_binds_same_basename_distinct_media_by_content(
    tmp_path: Path,
) -> None:
    from kingdee_slide.release import generate_release

    first = (
        b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2mp41first"
    )
    second = (
        b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2mp41second"
    )
    source = _write_two_video_release_input(
        tmp_path,
        ("a/demo.mp4", "b/demo.mp4"),
        (first, second),
    )
    output = tmp_path / "published" / "deck.html"

    released = generate_release(
        "standard",
        source,
        output,
        browser_qa_runner=_fake_browser,
    )

    assert released.ok, released.report.to_dict()
    assert released.manifest_path is not None
    soup = BeautifulSoup(output.read_text(encoding="utf-8"), "html.parser")
    urls = [str(video["src"]) for video in soup.select("video[src]")]
    assert len(urls) == 2
    assert urls[0] != urls[1]
    assert hashlib.sha256(first).hexdigest() in urls[0]
    assert hashlib.sha256(second).hexdigest() in urls[1]
    manifest = json.loads(released.manifest_path.read_text(encoding="utf-8"))
    assert len(manifest["media_sources"]) == 2
    assert {
        entry["field_pointer"] for entry in manifest["media_sources"]
    } == {
        "/sections/0/slides/0/components/0/data/file",
        "/sections/0/slides/1/components/0/data/file",
    }
    assert verify_delivery_bundle(output).ok


def test_release_accepts_deduplicated_media_asset_aliases(
    tmp_path: Path,
) -> None:
    from kingdee_slide.release import generate_release

    media_bytes = (
        b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2mp41same"
    )
    video_names = ("first.mp4", "second.mp4")
    for name in video_names:
        (tmp_path / name).write_bytes(media_bytes)
    old_source = tmp_path / "old-rendered-source.html"
    old_source.write_text(
        "<!doctype html><html><body>用户旧版已渲染材料</body></html>",
        encoding="utf-8",
    )
    raw = _complete_standard_input(content_count=2)
    raw["source_registry"][0]["file_name"] = old_source.name
    raw["source_registry"][0]["sha256"] = hashlib.sha256(
        old_source.read_bytes()
    ).hexdigest()
    for index, video_name in enumerate(video_names):
        slide = raw["sections"][0]["slides"][index]
        body_trace_id = f"trace-body-{index + 1:02d}"
        media_trace_id = f"trace-media-{index + 1:02d}"
        alt = f"产品演示 {index + 1}"
        slide["components"][0] = {
            "kind": "video",
            "data": {"file": video_name, "alt": alt},
            "source_refs": [body_trace_id, media_trace_id],
        }
        slide["source_refs"].append(media_trace_id)
        slide["intent"]["evidence_refs"].append(media_trace_id)
        body_trace = next(
            trace
            for trace in raw["source_trace"]
            if trace["id"] == body_trace_id
        )
        body_trace["field_path"] = (
            f"sections[0].slides[{index}].components[0].data.alt"
        )
        body_trace["field_pointer"] = (
            f"/sections/0/slides/{index}/components/0/data/alt"
        )
        body_trace["source_excerpt"] = alt
        media_trace = dict(body_trace)
        media_trace.update(
            {
                "id": media_trace_id,
                "field_path": (
                    f"sections[0].slides[{index}].components[0].data.src"
                ),
                "field_pointer": (
                    f"/sections/0/slides/{index}/components/0/data/src"
                ),
                "source_excerpt": video_name,
            }
        )
        raw["source_trace"].append(media_trace)
    source = tmp_path / "input.yaml"
    source.write_text(
        yaml.safe_dump(raw, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    output = tmp_path / "published" / "deck.html"

    released = generate_release(
        "standard",
        source,
        output,
        browser_qa_runner=_fake_browser,
    )

    assert released.ok, released.report.to_dict()
    assert released.manifest_path is not None
    manifest = json.loads(released.manifest_path.read_text(encoding="utf-8"))
    media_manifest_entry = next(
        entry
        for entry in manifest["media"]
        if entry["role"] == "media-manifest"
    )
    media_manifest_path = (
        released.manifest_path.parent / media_manifest_entry["path"]
    ).resolve()
    media_manifest = json.loads(
        media_manifest_path.read_text(encoding="utf-8")
    )
    assert len(media_manifest["assets"]) == 1
    assert verify_delivery_bundle(output).ok
