from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from bs4 import BeautifulSoup
from PIL import Image

from kingdee_slide.pipeline import generate_file, validate_artifact_file
from kingdee_slide.renderer.runtime import RUNTIME_JS
from kingdee_slide.validation.browser import run_browser_qa
from kingdee_slide.validation.issues import Issue, ValidationReport


def _large_png(path: Path) -> None:
    image = Image.frombytes("RGB", (1024, 1024), os.urandom(1024 * 1024 * 3))
    image.save(path, format="PNG")


def _fake_mp4(path: Path) -> None:
    path.write_bytes(b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2mp41media")


def _real_webm(path: Path) -> None:
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        pytest.skip("ffmpeg is required for real WebM browser validation")
    subprocess.run(
        [
            ffmpeg,
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=0x1771EB:s=640x360:d=1",
            "-an",
            "-c:v",
            "libvpx",
            "-pix_fmt",
            "yuv420p",
            "-y",
            str(path),
        ],
        check=True,
    )


def _write_input(path: Path, component: dict[str, object]) -> None:
    path.write_text(
        yaml.safe_dump(
            {
                "metadata": {"title": "多媒体演示", "classification": "04-internal"},
                "sections": [
                    {
                        "title": "产品能力",
                        "slides": [
                            {
                                "title": "媒体内容可离线播放",
                                "layout": "wide",
                                "components": [component],
                            }
                        ],
                    }
                ],
                "closing": {"title": "谢谢"},
            },
            allow_unicode=True,
            sort_keys=False,
        ),
        encoding="utf-8",
    )


def test_generation_browser_gate_receives_staged_package_with_final_topology(tmp_path: Path):
    image = tmp_path / "大图.png"
    _large_png(image)
    source = tmp_path / "input.yaml"
    _write_input(source, {"kind": "image", "data": {"file": image.name, "alt": "大图"}})
    output = tmp_path / "经营 汇报.html"
    seen: list[Path] = []

    def browser(path: Path) -> ValidationReport:
        seen.append(path)
        assert path.name == output.name
        assert path.parent != output.parent
        html = path.read_text(encoding="utf-8")
        soup = BeautifulSoup(html, "html.parser")
        manifest = str(soup.body["data-media-manifest"])
        assert "%E7%BB%8F%E8%90%A5%20%E6%B1%87%E6%8A%A5.assets" in manifest
        assert (path.parent / "经营 汇报.assets").is_dir()
        return ValidationReport()

    result = generate_file("standard", source, output, browser_runner=browser)

    assert result.ok, result.report.to_dict()
    assert seen
    assert output.exists()
    assert (tmp_path / "经营 汇报.assets").is_dir()
    assert not list(tmp_path.glob(".*.stage-*"))
    assert not list(tmp_path.glob(".*.media.lock"))


def test_video_generation_renders_controls_and_disables_html_only_save(tmp_path: Path):
    video = tmp_path / "demo.mp4"
    _fake_mp4(video)
    source = tmp_path / "input.yaml"
    _write_input(
        source,
        {"kind": "video", "data": {"file": video.name, "alt": "产品演示"}},
    )
    output = tmp_path / "deck.html"

    result = generate_file(
        "standard", source, output, browser_runner=lambda _: ValidationReport()
    )

    assert result.ok, result.report.to_dict()
    soup = BeautifulSoup(output.read_text(encoding="utf-8"), "html.parser")
    rendered = soup.select_one("video")
    assert rendered is not None
    assert rendered.has_attr("controls")
    assert rendered.has_attr("playsinline")
    assert rendered["preload"] == "metadata"
    save = soup.select_one('[data-action="save"]')
    assert save is not None and save.has_attr("disabled")
    assert save["aria-disabled"] == "true"
    assert "hasAttribute('data-media-manifest')" in RUNTIME_JS


def test_media_source_exclusivity_is_rejected_by_the_input_schema(tmp_path: Path):
    image = tmp_path / "small.png"
    Image.new("RGB", (24, 24), "#1771EB").save(image, format="PNG")
    source = tmp_path / "input.yaml"
    _write_input(
        source,
        {
            "kind": "image",
            "data": {
                "file": image.name,
                "src": "data:image/png;base64,AA==",
                "alt": "重复来源",
            },
        },
    )

    result = generate_file(
        "standard",
        source,
        tmp_path / "deck.html",
        browser_runner=lambda _: ValidationReport(),
    )

    assert not result.ok
    assert result.report.codes == ("input_schema_invalid",)


def test_browser_failure_preserves_existing_html_and_media_bundle(tmp_path: Path):
    output = tmp_path / "deck.html"
    output.write_text("old-html", encoding="utf-8")
    old_bundle = tmp_path / "deck.assets" / "b-aaaaaaaaaaaa"
    old_bundle.mkdir(parents=True)
    (old_bundle / "keep.txt").write_text("old-media", encoding="utf-8")
    image = tmp_path / "large.png"
    _large_png(image)
    source = tmp_path / "input.yaml"
    _write_input(source, {"kind": "image", "data": {"file": image.name, "alt": "大图"}})

    result = generate_file(
        "standard",
        source,
        output,
        browser_runner=lambda _: ValidationReport(
            (Issue("media_load_error", "video or image did not load"),)
        ),
    )

    assert not result.ok
    assert output.read_text(encoding="utf-8") == "old-html"
    assert (old_bundle / "keep.txt").read_text(encoding="utf-8") == "old-media"
    assert sorted(path.name for path in (tmp_path / "deck.assets").iterdir()) == [
        "b-aaaaaaaaaaaa"
    ]


def test_validate_artifact_detects_tampered_sidecar(tmp_path: Path):
    image = tmp_path / "large.png"
    _large_png(image)
    source = tmp_path / "input.yaml"
    _write_input(source, {"kind": "image", "data": {"file": image.name, "alt": "大图"}})
    output = tmp_path / "deck.html"
    generated = generate_file(
        "standard", source, output, browser_runner=lambda _: ValidationReport()
    )
    assert generated.ok

    media_file = next((tmp_path / "deck.assets").glob("b-*/images/*"))
    media_file.write_bytes(media_file.read_bytes() + b"tampered")
    validated = validate_artifact_file(
        output, browser_runner=lambda _: ValidationReport()
    )

    assert not validated.ok
    assert "media_digest_mismatch" in validated.report.codes


def test_validate_artifact_reports_a_broken_manifest_without_throwing(tmp_path: Path):
    image = tmp_path / "large.png"
    _large_png(image)
    source = tmp_path / "input.yaml"
    _write_input(source, {"kind": "image", "data": {"file": image.name, "alt": "大图"}})
    output = tmp_path / "deck.html"
    generated = generate_file(
        "standard", source, output, browser_runner=lambda _: ValidationReport()
    )
    assert generated.ok
    manifest = next((tmp_path / "deck.assets").glob("b-*/media-manifest.json"))
    manifest.write_text("{broken", encoding="utf-8")

    validated = validate_artifact_file(
        output, browser_runner=lambda _: ValidationReport()
    )

    assert not validated.ok
    assert "media_manifest_invalid" in validated.report.codes


def test_report_evidence_binds_media_manifest(tmp_path: Path):
    image = tmp_path / "large.png"
    _large_png(image)
    source = tmp_path / "input.yaml"
    _write_input(source, {"kind": "image", "data": {"file": image.name, "alt": "大图"}})
    output = tmp_path / "deck.html"
    report = tmp_path / "deck.validation.json"

    generated = generate_file(
        "standard",
        source,
        output,
        report_path=report,
        browser_runner=lambda _: ValidationReport(),
    )

    assert generated.ok
    evidence = json.loads(report.read_text(encoding="utf-8"))["evidence"]
    assert re.fullmatch(r"b-[0-9a-f]{12}", evidence["media"]["bundle_id"])
    assert re.fullmatch(r"[0-9a-f]{64}", evidence["media"]["manifest_sha256"])
    assert evidence["media"]["final_verified"] is True


def test_portable_package_keeps_relative_references_after_copy(tmp_path: Path):
    image = tmp_path / "large.png"
    _large_png(image)
    source = tmp_path / "input.yaml"
    _write_input(source, {"kind": "image", "data": {"file": image.name, "alt": "大图"}})
    output = tmp_path / "deck.html"
    assert generate_file(
        "standard", source, output, browser_runner=lambda _: ValidationReport()
    ).ok

    moved = tmp_path / "moved"
    moved.mkdir()
    shutil.copy2(output, moved / output.name)
    shutil.copytree(tmp_path / "deck.assets", moved / "deck.assets")
    checked_paths: list[Path] = []

    validated = validate_artifact_file(
        moved / "deck.html",
        browser_runner=lambda path: checked_paths.append(path) or ValidationReport(),
    )

    assert validated.ok, validated.report.to_dict()
    assert checked_paths == [moved / "deck.html"]


def test_cleanup_preserves_a_noncanonical_old_bundle(tmp_path: Path):
    first_image = tmp_path / "first.png"
    _large_png(first_image)
    source = tmp_path / "input.yaml"
    _write_input(
        source,
        {"kind": "image", "data": {"file": first_image.name, "alt": "第一张图"}},
    )
    output = tmp_path / "deck.html"
    assert generate_file(
        "standard", source, output, browser_runner=lambda _: ValidationReport()
    ).ok
    old_bundle = next((tmp_path / "deck.assets").glob("b-*"))
    manifest = old_bundle / "media-manifest.json"
    payload = json.loads(manifest.read_text(encoding="utf-8"))
    payload["deck_file"] = "tampered.html"
    manifest.write_text(json.dumps(payload), encoding="utf-8")

    second_image = tmp_path / "second.png"
    _large_png(second_image)
    _write_input(
        source,
        {"kind": "image", "data": {"file": second_image.name, "alt": "第二张图"}},
    )
    regenerated = generate_file(
        "standard", source, output, browser_runner=lambda _: ValidationReport()
    )

    assert regenerated.ok, regenerated.report.to_dict()
    assert old_bundle.is_dir()
    assert "media_cleanup_skipped" in regenerated.report.codes


def test_browser_qa_loads_video_caption_and_accepts_disabled_package_save(
    tmp_path: Path,
):
    video = tmp_path / "演示.webm"
    _real_webm(video)
    captions = tmp_path / "演示.zh-CN.vtt"
    captions.write_text(
        "WEBVTT\n\n00:00.000 --> 00:00.800\n离线播放正常\n",
        encoding="utf-8",
    )
    source = tmp_path / "input.yaml"
    _write_input(
        source,
        {
            "kind": "video",
            "data": {
                "file": video.name,
                "captions_file": captions.name,
                "alt": "产品演示",
                "caption": "视频与字幕随演示目录一起移动",
            },
        },
    )
    output = tmp_path / "deck.html"
    generated = generate_file(
        "standard", source, output, browser_runner=lambda _: ValidationReport()
    )
    assert generated.ok, generated.report.to_dict()

    result = run_browser_qa(
        output,
        viewports=[(1280, 720)],
        work_dir=tmp_path / "browser",
    )

    assert result.ok, result.report.to_dict()
    assert all(not slide.media_failures for slide in result.slides)
    assert result.runtime.save_button
    assert result.runtime.save_shortcut
    assert result.runtime.saved_file_reopens
    assert result.runtime.saved_file_clean
    assert result.evidence["media"]["final_verified"] is True


def test_browser_qa_reports_an_unplayable_video_as_a_media_load_error(tmp_path: Path):
    video = tmp_path / "broken.mp4"
    _fake_mp4(video)
    source = tmp_path / "input.yaml"
    _write_input(
        source,
        {"kind": "video", "data": {"file": video.name, "alt": "损坏视频"}},
    )
    output = tmp_path / "deck.html"
    generated = generate_file(
        "standard", source, output, browser_runner=lambda _: ValidationReport()
    )
    assert generated.ok, generated.report.to_dict()

    result = run_browser_qa(output, viewports=[(1280, 720)])

    assert "media_load_error" in result.report.codes


def test_browser_qa_fails_when_media_loads_but_manifest_is_invalid(tmp_path: Path):
    image = tmp_path / "large.png"
    _large_png(image)
    source = tmp_path / "input.yaml"
    _write_input(source, {"kind": "image", "data": {"file": image.name, "alt": "大图"}})
    output = tmp_path / "deck.html"
    assert generate_file(
        "standard", source, output, browser_runner=lambda _: ValidationReport()
    ).ok
    manifest = next((tmp_path / "deck.assets").glob("b-*/media-manifest.json"))
    payload = json.loads(manifest.read_text(encoding="utf-8"))
    payload["deck_file"] = "wrong.html"
    manifest.write_text(json.dumps(payload), encoding="utf-8")

    result = run_browser_qa(output, viewports=[(1280, 720)])

    assert "media_package_invalid" in result.report.codes


def test_concurrent_publish_serializes_bundle_and_html_replacement(tmp_path: Path):
    first_image = tmp_path / "first.png"
    second_image = tmp_path / "second.png"
    _large_png(first_image)
    _large_png(second_image)
    first_input = tmp_path / "first.yaml"
    second_input = tmp_path / "second.yaml"
    _write_input(
        first_input,
        {"kind": "image", "data": {"file": first_image.name, "alt": "第一张图"}},
    )
    _write_input(
        second_input,
        {"kind": "image", "data": {"file": second_image.name, "alt": "第二张图"}},
    )
    output = tmp_path / "deck.html"
    first_marker = tmp_path / "first.ready"
    second_marker = tmp_path / "second.ready"
    worker = r'''
import sys
import time
from pathlib import Path
from kingdee_slide.pipeline import generate_file
from kingdee_slide.validation.issues import ValidationReport

source, output, marker, peer = map(Path, sys.argv[1:])
def browser(_):
    marker.write_text("ready", encoding="utf-8")
    deadline = time.monotonic() + 10
    while not peer.exists() and time.monotonic() < deadline:
        time.sleep(0.02)
    return ValidationReport()

result = generate_file("standard", source, output, browser_runner=browser)
raise SystemExit(0 if result.ok else 1)
'''
    processes = [
        subprocess.Popen(
            [
                sys.executable,
                "-c",
                worker,
                str(source),
                str(output),
                str(marker),
                str(peer),
            ],
            cwd=Path(__file__).resolve().parents[1],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for source, marker, peer in (
            (first_input, first_marker, second_marker),
            (second_input, second_marker, first_marker),
        )
    ]
    results = [process.communicate(timeout=30) for process in processes]

    assert [process.returncode for process in processes] == [0, 0], results
    validated = validate_artifact_file(
        output, browser_runner=lambda _: ValidationReport()
    )
    assert validated.ok, validated.report.to_dict()
    assert len(list((tmp_path / "deck.assets").glob("b-*"))) == 1
