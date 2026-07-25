from __future__ import annotations

import hashlib
import importlib
import json
import os
from pathlib import Path
from types import ModuleType

import pytest

from kingdee_slide.validation.browser import BrowserRuntimeResult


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


def _stage_complete_bundle(tmp_path: Path, delivery: ModuleType):
    material_root = tmp_path / "material"
    material_root.mkdir()

    artifact = material_root / "deck.html"
    artifact.write_text(
        '<!doctype html><html><body data-scenario="standard" '
        'data-deck-id="delivery-contract">'
        '<section id="slide-01" class="slide">交付合同</section>'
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
