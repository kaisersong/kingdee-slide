from __future__ import annotations

import hashlib
import importlib
import json
import os
from pathlib import Path
from types import ModuleType

import pytest

from kingdee_slide.media import prepare_media_input
from kingdee_slide.validation.browser import BrowserRuntimeResult
from kingdee_slide.validation.issues import Issue, ValidationReport


RUN_ID = "run-20260724-001"
VIEWPORTS = ((1280, 720), (1440, 900), (1920, 1080), (390, 844))


def _delivery_api() -> ModuleType:
    """Load the production delivery API inside each test so missing work is RED."""

    return importlib.import_module("kingdee_slide.delivery")


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write_report(
    path: Path,
    *,
    artifact_sha256: str,
    browser: bool = False,
) -> None:
    payload: dict[str, object] = {
        "ok": True,
        "issues": [],
        "evidence": {
            "run_id": RUN_ID,
            "artifact_sha256": artifact_sha256,
        },
    }
    if browser:
        runtime = {
            key: True
            for key in BrowserRuntimeResult().to_dict()
        }
        payload.update(
            {
                "runtime": runtime,
                "viewports": [
                    {
                        "width": width,
                        "height": height,
                        "runtime": runtime,
                        "slides": [{"slide_id": "slide-01"}],
                    }
                    for width, height in VIEWPORTS
                ],
                "screenshots": [
                    f"screenshots/{width}x{height}-slide-01.png"
                    for width, height in VIEWPORTS
                ],
            }
        )
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def _stage_complete_bundle(
    tmp_path: Path,
    delivery: ModuleType,
    *,
    with_media: bool = False,
):
    material_root = tmp_path / "material"
    material_root.mkdir()

    artifact = material_root / "deck.html"
    media_attribute = ""
    media_markup = ""
    if with_media:
        video = material_root / "demo.mp4"
        video.write_bytes(
            b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2mp41media"
        )
        prepared = prepare_media_input(
            {
                "metadata": {"title": "媒体交付"},
                "sections": [
                    {
                        "title": "媒体",
                        "slides": [
                            {
                                "title": "视频",
                                "components": [
                                    {
                                        "kind": "video",
                                        "data": {
                                            "file": video.name,
                                            "alt": "产品演示",
                                        },
                                    }
                                ],
                            }
                        ],
                    }
                ],
            },
            source_root=material_root,
            output_name=artifact.name,
        )
        assert prepared.bundle is not None
        prepared.bundle.materialize(material_root)
        media_source = prepared.payload["sections"][0]["slides"][0][
            "components"
        ][0]["data"]["src"]
        media_attribute = (
            f' data-media-manifest="{prepared.bundle.manifest_url}"'
        )
        media_markup = f'<video src="{media_source}"></video>'
    artifact.write_text(
        '<!doctype html><html><body data-scenario="standard" '
        f'data-deck-id="delivery-contract"{media_attribute}>'
        '<section id="slide-01" class="slide">交付合同'
        f"{media_markup}</section>"
        "</body></html>",
        encoding="utf-8",
    )
    artifact_sha256 = _sha256(artifact)

    input_path = material_root / "input.yaml"
    input_path.write_text(
        "metadata:\n  title: 交付合同\nsections: []\n",
        encoding="utf-8",
    )
    source_path = material_root / "old-rendered-source.html"
    source_path.write_text(
        "<!doctype html><html><body>旧稿来源</body></html>",
        encoding="utf-8",
    )

    reports: dict[str, Path] = {}
    for name in ("generate", "browser", "final"):
        report = material_root / f"{name}-report.json"
        _write_report(
            report,
            artifact_sha256=artifact_sha256,
            browser=name == "browser",
        )
        reports[name] = report

    screenshots: list[Path] = []
    for width, height in VIEWPORTS:
        screenshot = material_root / f"{width}x{height}-slide-01.png"
        screenshot.write_bytes(f"png:{width}x{height}".encode())
        screenshots.append(screenshot)

    bundle = delivery.stage_delivery_bundle(
        stage_root=tmp_path / "delivery-stage",
        artifact_path=artifact,
        input_path=input_path,
        source_paths={"old-html": source_path},
        report_paths=reports,
        screenshot_paths=screenshots,
        run_id=RUN_ID,
    )
    return bundle, artifact_sha256


@pytest.mark.parametrize("mutation", ("missing", "tampered"))
def test_verify_delivery_rejects_missing_or_tampered_evidence(
    tmp_path: Path,
    mutation: str,
) -> None:
    delivery = _delivery_api()
    bundle, _ = _stage_complete_bundle(tmp_path, delivery)
    output = tmp_path / "published" / "deck.html"

    installed = delivery.install_delivery_bundle(bundle, output)

    assert installed.ok, installed.report.to_dict()
    manifest = json.loads(installed.manifest_path.read_text(encoding="utf-8"))
    if mutation == "missing":
        entry = manifest["screenshots"][0]
        expected_code = "delivery_file_missing"
        (installed.manifest_path.parent / entry["path"]).unlink()
    else:
        entry = manifest["reports"]["generate"]
        expected_code = "delivery_hash_mismatch"
        report_path = installed.manifest_path.parent / entry["path"]
        report_path.write_bytes(report_path.read_bytes() + b"\ntampered")

    verified = delivery.verify_delivery_bundle(output)

    assert not verified.ok
    assert expected_code in verified.report.codes


def test_manifest_binds_every_delivery_file_to_one_run_and_artifact_hash(
    tmp_path: Path,
) -> None:
    delivery = _delivery_api()
    bundle, artifact_sha256 = _stage_complete_bundle(tmp_path, delivery)
    manifest = json.loads(bundle.manifest_path.read_text(encoding="utf-8"))

    assert manifest["run_id"] == RUN_ID
    assert manifest["artifact_sha256"] == artifact_sha256
    assert set(manifest["reports"]) == {"generate", "browser", "final"}
    assert len(manifest["sources"]) == 1
    assert len(manifest["screenshots"]) == len(VIEWPORTS)

    entries = [
        manifest["artifact"],
        manifest["input"],
        *manifest["sources"],
        *manifest["reports"].values(),
        *manifest["screenshots"],
    ]
    for entry in entries:
        assert entry["run_id"] == RUN_ID
        assert entry["artifact_sha256"] == artifact_sha256
        assert len(entry["sha256"]) == 64
        assert entry["bytes"] > 0
        assert not Path(entry["path"]).is_absolute()


def test_install_failure_keeps_previous_html(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    delivery = _delivery_api()
    bundle, _ = _stage_complete_bundle(tmp_path, delivery)
    output = tmp_path / "published" / "deck.html"
    output.parent.mkdir()
    output.write_text("previous-known-good-html", encoding="utf-8")
    real_replace = os.replace

    def fail_at_html_commit(
        source: str | os.PathLike[str],
        target: str | os.PathLike[str],
    ):
        if Path(target) == output:
            raise OSError("simulated final HTML install failure")
        return real_replace(source, target)

    monkeypatch.setattr(delivery.os, "replace", fail_at_html_commit)

    installed = delivery.install_delivery_bundle(bundle, output)

    assert not installed.ok
    assert "delivery_publish_error" in installed.report.codes
    assert output.read_text(encoding="utf-8") == "previous-known-good-html"


def test_complete_delivery_bundle_installs_and_verifies(
    tmp_path: Path,
) -> None:
    delivery = _delivery_api()
    bundle, artifact_sha256 = _stage_complete_bundle(tmp_path, delivery)
    output = tmp_path / "published" / "deck.html"

    installed = delivery.install_delivery_bundle(bundle, output)
    verified = delivery.verify_delivery_bundle(output)

    assert installed.ok, installed.report.to_dict()
    assert installed.output_path == output
    assert installed.manifest_path == (
        output.parent
        / f"{output.stem}.evidence"
        / artifact_sha256
        / "delivery-manifest.json"
    )
    assert _sha256(output) == artifact_sha256
    assert verified.ok, verified.report.to_dict()
    assert verified.manifest_path == installed.manifest_path


def test_media_files_are_manifested_and_tampering_fails_verification(
    tmp_path: Path,
) -> None:
    delivery = _delivery_api()
    bundle, artifact_sha256 = _stage_complete_bundle(
        tmp_path,
        delivery,
        with_media=True,
    )
    manifest = json.loads(bundle.manifest_path.read_text(encoding="utf-8"))
    output = tmp_path / "published" / "deck.html"

    assert manifest["media"]
    assert all(entry["run_id"] == RUN_ID for entry in manifest["media"])
    assert all(
        entry["artifact_sha256"] == artifact_sha256
        for entry in manifest["media"]
    )

    installed = delivery.install_delivery_bundle(bundle, output)
    assert installed.ok, installed.report.to_dict()
    media_file = next((output.parent / "deck.assets").glob("b-*/videos/*"))
    media_file.write_bytes(media_file.read_bytes() + b"tampered")

    verified = delivery.verify_delivery_bundle(output)

    assert not verified.ok
    assert {
        "delivery_hash_mismatch",
        "media_digest_mismatch",
    }.intersection(verified.report.codes)


def test_html_commit_failure_removes_new_media_and_evidence(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    delivery = _delivery_api()
    bundle, artifact_sha256 = _stage_complete_bundle(
        tmp_path,
        delivery,
        with_media=True,
    )
    output = tmp_path / "published" / "deck.html"
    output.parent.mkdir()
    output.write_text("previous-known-good-html", encoding="utf-8")
    real_replace = os.replace

    def fail_at_html_commit(
        source: str | os.PathLike[str],
        target: str | os.PathLike[str],
    ):
        if Path(target) == output:
            raise OSError("simulated final HTML install failure")
        return real_replace(source, target)

    monkeypatch.setattr(delivery.os, "replace", fail_at_html_commit)

    installed = delivery.install_delivery_bundle(bundle, output)

    assert not installed.ok
    assert output.read_text(encoding="utf-8") == "previous-known-good-html"
    assert not (output.parent / "deck.assets").exists()
    assert not (
        output.parent / "deck.evidence" / artifact_sha256
    ).exists()


def test_post_commit_verification_rollback_fsyncs_output_directory(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    delivery = _delivery_api()
    bundle, _ = _stage_complete_bundle(tmp_path, delivery)
    output = tmp_path / "published" / "deck.html"
    output.parent.mkdir()
    output.write_text("previous-known-good-html", encoding="utf-8")
    events: list[tuple[str, Path, Path | None]] = []
    real_replace = delivery.os.replace
    real_fsync = delivery._fsync_directory

    def recording_replace(
        source: str | os.PathLike[str],
        target: str | os.PathLike[str],
    ) -> None:
        events.append(("replace", Path(source), Path(target)))
        real_replace(source, target)

    def recording_fsync(path: Path) -> None:
        events.append(("fsync", Path(path), None))
        real_fsync(path)

    monkeypatch.setattr(delivery.os, "replace", recording_replace)
    monkeypatch.setattr(delivery, "_fsync_directory", recording_fsync)
    monkeypatch.setattr(
        delivery,
        "verify_delivery_bundle",
        lambda _: delivery.DeliveryResult(
            ValidationReport((Issue("forced_failure", "forced failure"),))
        ),
    )

    installed = delivery.install_delivery_bundle(bundle, output)

    assert not installed.ok
    assert output.read_text(encoding="utf-8") == "previous-known-good-html"
    restore_index = max(
        index
        for index, event in enumerate(events)
        if event[0] == "replace" and event[2] == output
    )
    assert (
        "fsync",
        output.parent,
        None,
    ) in events[restore_index + 1 :]


def test_rollback_fsync_failure_retains_new_delivery_dependencies(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    delivery = _delivery_api()
    bundle, artifact_sha256 = _stage_complete_bundle(
        tmp_path,
        delivery,
        with_media=True,
    )
    output = tmp_path / "published" / "deck.html"
    output.parent.mkdir()
    output.write_text("previous-known-good-html", encoding="utf-8")
    real_fsync = delivery._fsync_directory
    output_fsync_count = 0

    def fail_rollback_fsync(path: Path) -> None:
        nonlocal output_fsync_count
        if Path(path) == output.parent:
            output_fsync_count += 1
            if output_fsync_count == 2:
                raise OSError("forced rollback fsync failure")
        real_fsync(path)

    monkeypatch.setattr(
        delivery,
        "_fsync_directory",
        fail_rollback_fsync,
    )
    monkeypatch.setattr(
        delivery,
        "verify_delivery_bundle",
        lambda _: delivery.DeliveryResult(
            ValidationReport((Issue("forced_failure", "forced failure"),))
        ),
    )

    installed = delivery.install_delivery_bundle(bundle, output)

    assert not installed.ok
    assert "delivery_publish_error" in installed.report.codes
    assert (
        output.parent / "deck.evidence" / artifact_sha256
    ).is_dir()
    assert (output.parent / "deck.assets").is_dir()


def test_install_rejects_unlisted_evidence_symlink(
    tmp_path: Path,
) -> None:
    delivery = _delivery_api()
    bundle, _ = _stage_complete_bundle(tmp_path, delivery)
    secret = tmp_path / "secret.txt"
    secret.write_text("TOP-SECRET", encoding="utf-8")
    (bundle.manifest_path.parent / "unlisted-secret.txt").symlink_to(secret)
    output = tmp_path / "published" / "deck.html"

    installed = delivery.install_delivery_bundle(bundle, output)

    assert not installed.ok
    assert {
        "delivery_manifest_invalid",
        "delivery_path_invalid",
    }.intersection(installed.report.codes)
    assert not output.exists()
    assert not (output.parent / "deck.evidence").exists()


def test_verify_delivery_rejects_duplicate_media_manifest_entries(
    tmp_path: Path,
) -> None:
    delivery = _delivery_api()
    bundle, _ = _stage_complete_bundle(
        tmp_path,
        delivery,
        with_media=True,
    )
    output = tmp_path / "published" / "deck.html"
    installed = delivery.install_delivery_bundle(bundle, output)
    assert installed.ok, installed.report.to_dict()
    manifest = json.loads(installed.manifest_path.read_text(encoding="utf-8"))
    manifest["media"].append(dict(manifest["media"][0]))
    installed.manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    verified = delivery.verify_delivery_bundle(output)

    assert not verified.ok
    assert "delivery_manifest_invalid" in verified.report.codes


def test_verify_delivery_rejects_duplicate_evidence_manifest_entries(
    tmp_path: Path,
) -> None:
    delivery = _delivery_api()
    bundle, _ = _stage_complete_bundle(tmp_path, delivery)
    output = tmp_path / "published" / "deck.html"
    installed = delivery.install_delivery_bundle(bundle, output)
    assert installed.ok, installed.report.to_dict()
    manifest = json.loads(installed.manifest_path.read_text(encoding="utf-8"))
    manifest["screenshots"].append(dict(manifest["screenshots"][0]))
    installed.manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    verified = delivery.verify_delivery_bundle(output)

    assert not verified.ok
    assert "delivery_manifest_invalid" in verified.report.codes
