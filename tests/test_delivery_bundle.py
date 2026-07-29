from __future__ import annotations

import copy
import hashlib
import importlib
import json
import os
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
import yaml

from kingdee_slide.media import prepare_media_input
from kingdee_slide.renderer.html import render_deck
from kingdee_slide.scenarios.standard import STANDARD_SCENARIO
from kingdee_slide.validation.browser import BrowserRuntimeResult
from kingdee_slide.validation.ir import validate_deck_or_raise
from kingdee_slide.validation.issues import Issue, ValidationReport

from test_standard_quality_closure import _complete_standard_input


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
    coverage_matrix: dict[str, Any] | None = None,
    slide_ids: tuple[str, ...] = ("slide-01",),
) -> None:
    payload: dict[str, object] = {
        "ok": True,
        "issues": [],
        "evidence": {
            "run_id": RUN_ID,
            "artifact_sha256": artifact_sha256,
        },
    }
    if coverage_matrix is not None:
        evidence = payload["evidence"]
        assert isinstance(evidence, dict)
        evidence["source_trace_coverage_matrix"] = coverage_matrix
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
                    for width, height in VIEWPORTS
                ],
                "screenshots": [
                    f"screenshots/{width}x{height}-slide-{index:02d}.png"
                    for width, height in VIEWPORTS
                    for index in range(1, len(slide_ids) + 1)
                ],
            }
        )
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def _delivery_input(source_name: str, source_text: str) -> dict[str, Any]:
    raw = _complete_standard_input()
    raw["metadata"]["deck_id"] = "delivery-contract"
    raw["source_registry"][0]["file_name"] = source_name
    raw["source_registry"][0]["sha256"] = hashlib.sha256(
        source_text.encode("utf-8")
    ).hexdigest()
    return raw


def _stage_complete_bundle(
    tmp_path: Path,
    delivery: ModuleType,
    *,
    with_media: bool = False,
    input_payload: dict[str, Any] | None = None,
    artifact_payload: dict[str, Any] | None = None,
    source_text: str = "<!doctype html><html><body>旧稿来源</body></html>",
):
    material_root = tmp_path / "material"
    material_root.mkdir()

    artifact = material_root / "deck.html"
    source_path = material_root / "old-rendered-source.html"
    source_path.write_text(source_text, encoding="utf-8")
    raw_input = input_payload or _delivery_input(source_path.name, source_text)
    render_input = artifact_payload or raw_input
    if with_media:
        video = material_root / "demo.mp4"
        video.write_bytes(
            b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2mp41media"
        )
        for payload in {id(raw_input): raw_input, id(render_input): render_input}.values():
            slide = payload["sections"][0]["slides"][0]
            body_trace = next(
                trace
                for trace in payload["source_trace"]
                if trace["id"] == "trace-body-01"
            )
            body_trace["field_path"] = (
                "sections[0].slides[0].components[0].data.alt"
            )
            body_trace["field_pointer"] = (
                "/sections/0/slides/0/components/0/data/alt"
            )
            body_trace["source_excerpt"] = "产品演示"
            media_trace = dict(body_trace)
            media_trace.update(
                {
                    "id": "trace-media-01",
                    "field_path": (
                        "sections[0].slides[0].components[0].data.src"
                    ),
                    "field_pointer": (
                        "/sections/0/slides/0/components/0/data/src"
                    ),
                    "source_excerpt": video.name,
                }
            )
            payload["source_trace"].append(media_trace)
            slide["components"][0] = {
                "kind": "video",
                "data": {"file": video.name, "alt": "产品演示"},
                "source_refs": ["trace-body-01", "trace-media-01"],
            }
            slide["source_refs"].append("trace-media-01")
            slide["intent"]["evidence_refs"].append("trace-media-01")
    prepared = prepare_media_input(
        render_input,
        source_root=material_root,
        output_root=material_root,
        output_name=artifact.name,
    )
    if prepared.bundle is not None:
        prepared.bundle.materialize(material_root)
    model = STANDARD_SCENARIO.normalize(prepared.payload, strict=True)
    deck = STANDARD_SCENARIO.plan(model)
    validated = validate_deck_or_raise(
        deck,
        scenario=STANDARD_SCENARIO,
        model=model,
    )
    artifact.write_text(render_deck(validated), encoding="utf-8")
    artifact_sha256 = _sha256(artifact)

    input_path = material_root / "input.yaml"
    input_path.write_text(
        yaml.safe_dump(raw_input, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    coverage_matrix = deck.metadata[
        "source_trace_coverage_matrix"
    ]
    slide_ids = tuple(slide.id for slide in deck.slides)

    reports: dict[str, Path] = {}
    for name in ("generate", "browser", "final"):
        report = material_root / f"{name}-report.json"
        _write_report(
            report,
            artifact_sha256=artifact_sha256,
            browser=name == "browser",
            coverage_matrix=coverage_matrix if name == "generate" else None,
            slide_ids=slide_ids,
        )
        reports[name] = report

    screenshots: list[Path] = []
    for width, height in VIEWPORTS:
        for index in range(1, len(slide_ids) + 1):
            screenshot = (
                material_root
                / f"{width}x{height}-slide-{index:02d}.png"
            )
            screenshot.write_bytes(
                f"png:{width}x{height}:{index}".encode()
            )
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


def _stage_meeting_bundle(
    tmp_path: Path,
    delivery: ModuleType,
):
    material_root = tmp_path / "meeting-material"
    material_root.mkdir()
    artifact = material_root / "deck.html"
    artifact.write_text(
        '<!doctype html><html><body data-scenario="meeting-report" '
        'data-deck-id="meeting-delivery">'
        '<section id="slide-01" class="slide">会议交付</section>'
        "</body></html>",
        encoding="utf-8",
    )
    artifact_sha256 = _sha256(artifact)
    input_path = material_root / "meeting.yaml"
    input_path.write_text(
        "meeting:\n  title: 会议交付\nreport:\n  summary: 形成共识\n",
        encoding="utf-8",
    )
    first_source = material_root / "first.html"
    first_source.write_text("第一份会议来源", encoding="utf-8")
    second_source = material_root / "second.md"
    second_source.write_text("第二份会议来源", encoding="utf-8")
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
    return delivery.stage_delivery_bundle(
        stage_root=tmp_path / "meeting-delivery-stage",
        artifact_path=artifact,
        input_path=input_path,
        source_paths={"first": first_source, "second": second_source},
        report_paths=reports,
        screenshot_paths=screenshots,
        run_id=RUN_ID,
    )


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def _refresh_entry(entry: dict[str, Any], path: Path) -> None:
    entry["sha256"] = _sha256(path)
    entry["bytes"] = path.stat().st_size


def _rewrite_manifested_input_title(
    manifest_path: Path,
    *,
    title: str,
) -> None:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    input_entry = manifest["input"]
    input_path = manifest_path.parent / input_entry["path"]
    payload = yaml.safe_load(input_path.read_text(encoding="utf-8"))
    payload["sections"][0]["slides"][0]["title"] = title
    title_trace = next(
        trace
        for trace in payload["source_trace"]
        if trace["id"] == "trace-title-01"
    )
    title_trace["source_excerpt"] = title
    input_path.write_text(
        yaml.safe_dump(payload, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    _refresh_entry(input_entry, input_path)
    _write_json(manifest_path, manifest)


def _tamper_generate_coverage(manifest_path: Path, mutation: str) -> None:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    generate_entry = manifest["reports"]["generate"]
    generate_path = manifest_path.parent / generate_entry["path"]
    generate_report = json.loads(generate_path.read_text(encoding="utf-8"))
    evidence = generate_report["evidence"]
    if mutation == "missing":
        evidence.pop("source_trace_coverage_matrix")
    else:
        matrix = evidence["source_trace_coverage_matrix"]
        matrix["entries"][0]["identity"] = "sections[99].slides[99]"
    _write_json(generate_path, generate_report)
    _refresh_entry(generate_entry, generate_path)
    _write_json(manifest_path, manifest)


def _evidence_snapshot(root: Path) -> dict[str, bytes]:
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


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
    assert len(manifest["screenshots"]) == len(VIEWPORTS) * 4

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


@pytest.mark.parametrize(
    "mutation",
    (
        "unknown-root-field",
        "schema-version",
        "scenario",
        "deck-id",
        "viewport-order",
    ),
)
def test_verify_manifest_rejects_open_version_or_artifact_binding_drift(
    tmp_path: Path,
    mutation: str,
) -> None:
    delivery = _delivery_api()
    bundle, _ = _stage_complete_bundle(tmp_path, delivery)
    output = tmp_path / "published" / "deck.html"
    installed = delivery.install_delivery_bundle(bundle, output)
    assert installed.ok, installed.report.to_dict()
    assert installed.manifest_path is not None
    manifest = json.loads(installed.manifest_path.read_text(encoding="utf-8"))

    if mutation == "unknown-root-field":
        manifest["unexpected"] = True
    elif mutation == "schema-version":
        manifest["schema_version"] = 3
    elif mutation == "scenario":
        manifest["scenario"] = "meeting-report"
    elif mutation == "deck-id":
        manifest["deck_id"] = "different-deck"
    else:
        manifest["viewports"].reverse()
    installed.manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    verified = delivery.verify_delivery_bundle(output)

    assert not verified.ok
    assert {
        "delivery_manifest_invalid",
        "delivery_binding_mismatch",
    }.intersection(verified.report.codes)


@pytest.mark.parametrize(
    ("entry_name", "field", "value"),
    (
        ("artifact", "unexpected", "accepted"),
        ("artifact", "role", "input"),
        ("artifact", "sha256", "0" * 63),
        ("input", "role", "artifact"),
        ("input", "bytes", 0),
        ("input", "bytes", True),
        ("source", "unexpected", "accepted"),
        ("source", "role", "screenshot"),
        ("source", "source_id", "forged-source"),
        ("source", "file_name", "forged-source.pdf"),
        ("report", "role", "source"),
        ("report", "report", "final"),
        ("screenshot", "role", "source"),
        ("media", "unexpected", "accepted"),
        ("media", "role", "source"),
        ("media", "bundle_id", "b-000000000000"),
        ("media_source", "unexpected", "accepted"),
        ("media_source", "role", "source"),
        ("media_source", "field_pointer", "/forged"),
        ("media_source", "media_role", "image"),
        ("media_source", "source_name", "forged.mp4"),
        ("media_source", "declared_value_sha256", "0" * 64),
    ),
)
def test_verify_manifest_rejects_unknown_or_forged_nested_entry_metadata(
    tmp_path: Path,
    entry_name: str,
    field: str,
    value: Any,
) -> None:
    delivery = _delivery_api()
    bundle, _ = _stage_complete_bundle(
        tmp_path,
        delivery,
        with_media=entry_name in {"media", "media_source"},
    )
    output = tmp_path / "published" / "deck.html"
    installed = delivery.install_delivery_bundle(bundle, output)
    assert installed.ok, installed.report.to_dict()
    assert installed.manifest_path is not None
    manifest = json.loads(installed.manifest_path.read_text(encoding="utf-8"))
    entries = {
        "artifact": manifest["artifact"],
        "input": manifest["input"],
        "source": manifest["sources"][0],
        "report": manifest["reports"]["generate"],
        "screenshot": manifest["screenshots"][0],
    }
    if entry_name == "media":
        entries["media"] = manifest["media"][0]
    elif entry_name == "media_source":
        entries["media_source"] = manifest["media_sources"][0]
    entry = entries[entry_name]
    entry[field] = value
    _write_json(installed.manifest_path, manifest)

    verified = delivery.verify_delivery_bundle(output)

    assert not verified.ok
    assert "delivery_manifest_invalid" in verified.report.codes


def test_verify_manifest_binds_canonical_viewports_to_browser_report(
    tmp_path: Path,
) -> None:
    delivery = _delivery_api()
    bundle, _ = _stage_complete_bundle(tmp_path, delivery)
    output = tmp_path / "published" / "deck.html"
    installed = delivery.install_delivery_bundle(bundle, output)
    assert installed.ok, installed.report.to_dict()
    assert installed.manifest_path is not None
    manifest = json.loads(installed.manifest_path.read_text(encoding="utf-8"))
    browser_entry = manifest["reports"]["browser"]
    browser_path = installed.manifest_path.parent / browser_entry["path"]
    browser_report = json.loads(browser_path.read_text(encoding="utf-8"))
    browser_report["viewports"].reverse()
    browser_path.write_text(
        json.dumps(browser_report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    browser_entry["sha256"] = _sha256(browser_path)
    browser_entry["bytes"] = browser_path.stat().st_size
    installed.manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    verified = delivery.verify_delivery_bundle(output)

    assert not verified.ok
    assert {
        "delivery_binding_mismatch",
        "delivery_report_invalid",
    }.intersection(verified.report.codes)


def test_verify_manifest_binds_screenshot_entries_to_browser_report(
    tmp_path: Path,
) -> None:
    delivery = _delivery_api()
    bundle, _ = _stage_complete_bundle(tmp_path, delivery)
    output = tmp_path / "published" / "deck.html"
    installed = delivery.install_delivery_bundle(bundle, output)
    assert installed.ok, installed.report.to_dict()
    assert installed.manifest_path is not None
    manifest = json.loads(installed.manifest_path.read_text(encoding="utf-8"))
    screenshot_entry = manifest["screenshots"][0]
    original = installed.manifest_path.parent / screenshot_entry["path"]
    renamed = original.with_name("not-in-browser-report.png")
    original.rename(renamed)
    screenshot_entry["path"] = renamed.relative_to(
        installed.manifest_path.parent
    ).as_posix()
    _write_json(installed.manifest_path, manifest)

    verified = delivery.verify_delivery_bundle(output)

    assert not verified.ok
    assert "delivery_binding_mismatch" in verified.report.codes


@pytest.mark.parametrize("mutation", ("missing", "forged"))
def test_install_rejects_missing_or_forged_standard_coverage_matrix(
    tmp_path: Path,
    mutation: str,
) -> None:
    delivery = _delivery_api()
    bundle, _ = _stage_complete_bundle(tmp_path, delivery)
    _tamper_generate_coverage(bundle.manifest_path, mutation)
    output = tmp_path / "published" / "deck.html"
    output.parent.mkdir()
    previous = b"previous-known-good-html"
    output.write_bytes(previous)

    installed = delivery.install_delivery_bundle(bundle, output)

    assert not installed.ok
    assert "delivery_report_invalid" in installed.report.codes
    assert output.read_bytes() == previous
    assert not (output.parent / "deck.evidence").exists()


@pytest.mark.parametrize("mutation", ("missing", "forged"))
def test_verify_rejects_missing_or_forged_standard_coverage_matrix(
    tmp_path: Path,
    mutation: str,
) -> None:
    delivery = _delivery_api()
    bundle, _ = _stage_complete_bundle(tmp_path, delivery)
    output = tmp_path / "published" / "deck.html"
    installed = delivery.install_delivery_bundle(bundle, output)
    assert installed.ok, installed.report.to_dict()
    assert installed.manifest_path is not None
    _tamper_generate_coverage(installed.manifest_path, mutation)

    verified = delivery.verify_delivery_bundle(output)

    assert not verified.ok
    assert "delivery_report_invalid" in verified.report.codes


@pytest.mark.parametrize(
    ("mutation", "message"),
    (
        ("invalid_scenario", "does not pass scenario validation"),
        ("partial_coverage", "coverage matrix must be complete"),
        ("deck_id_mismatch", "standard input deck_id does not match artifact"),
    ),
)
def test_stage_rejects_invalid_or_incomplete_standard_contract(
    tmp_path: Path,
    mutation: str,
    message: str,
) -> None:
    delivery = _delivery_api()
    source_text = "<!doctype html><html><body>旧稿来源</body></html>"
    raw = _delivery_input("old-rendered-source.html", source_text)
    slide = raw["sections"][0]["slides"][0]
    if mutation == "invalid_scenario":
        slide["layout"] = "two-column"
    elif mutation == "partial_coverage":
        slide["components"][0]["source_refs"] = []
    else:
        raw["metadata"]["deck_id"] = "different-input-deck"

    with pytest.raises(ValueError, match=message):
        _stage_complete_bundle(
            tmp_path,
            delivery,
            input_payload=raw,
            artifact_payload=_delivery_input(
                "old-rendered-source.html",
                source_text,
            ),
            source_text=source_text,
        )


def test_verify_rejects_standard_input_deck_id_drift(
    tmp_path: Path,
) -> None:
    delivery = _delivery_api()
    bundle, _ = _stage_complete_bundle(tmp_path, delivery)
    output = tmp_path / "published" / "deck.html"
    installed = delivery.install_delivery_bundle(bundle, output)
    assert installed.ok, installed.report.to_dict()
    assert installed.manifest_path is not None
    manifest = json.loads(installed.manifest_path.read_text(encoding="utf-8"))
    input_entry = manifest["input"]
    input_path = installed.manifest_path.parent / input_entry["path"]
    input_payload = yaml.safe_load(input_path.read_text(encoding="utf-8"))
    input_payload["metadata"]["deck_id"] = "different-input-deck"
    input_path.write_text(
        yaml.safe_dump(input_payload, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    _refresh_entry(input_entry, input_path)
    _write_json(installed.manifest_path, manifest)

    verified = delivery.verify_delivery_bundle(output)

    assert not verified.ok
    assert "delivery_binding_mismatch" in verified.report.codes


@pytest.mark.parametrize(
    "content_field",
    ("title", "component-body", "component-role"),
)
def test_stage_rejects_same_shape_artifact_with_stale_content(
    tmp_path: Path,
    content_field: str,
) -> None:
    delivery = _delivery_api()
    source_text = "<!doctype html><html><body>旧稿来源</body></html>"
    artifact_input = _delivery_input(
        "old-rendered-source.html",
        source_text,
    )
    current_input = copy.deepcopy(artifact_input)
    if content_field == "title":
        current_value = "当前输入中的新结论"
        current_input["sections"][0]["slides"][0]["title"] = current_value
        trace_id = "trace-title-01"
    elif content_field == "component-body":
        current_value = "当前输入中的新正文"
        current_input["sections"][0]["slides"][0]["components"][0][
            "data"
        ]["text"] = current_value
        trace_id = "trace-body-01"
    else:
        component = current_input["sections"][0]["slides"][0][
            "components"
        ][0]
        current_value = component["data"]["text"]
        component["kind"] = "quote"
        trace_id = "trace-body-01"
    next(
        trace
        for trace in current_input["source_trace"]
        if trace["id"] == trace_id
    )["source_excerpt"] = current_value

    with pytest.raises(ValueError, match="artifact content"):
        _stage_complete_bundle(
            tmp_path,
            delivery,
            input_payload=current_input,
            artifact_payload=artifact_input,
            source_text=source_text,
        )


@pytest.mark.parametrize("phase", ("install", "verify"))
def test_install_and_verify_reject_stale_artifact_content_binding(
    tmp_path: Path,
    phase: str,
) -> None:
    delivery = _delivery_api()
    bundle, _ = _stage_complete_bundle(tmp_path, delivery)
    output = tmp_path / "published" / "deck.html"
    if phase == "install":
        _rewrite_manifested_input_title(
            bundle.manifest_path,
            title="安装前已变化的新结论",
        )
        result = delivery.install_delivery_bundle(bundle, output)
    else:
        installed = delivery.install_delivery_bundle(bundle, output)
        assert installed.ok, installed.report.to_dict()
        assert installed.manifest_path is not None
        _rewrite_manifested_input_title(
            installed.manifest_path,
            title="安装后已变化的新结论",
        )
        result = delivery.verify_delivery_bundle(output)

    assert not result.ok
    assert "delivery_binding_mismatch" in result.report.codes


def test_verify_rejects_ok_report_with_fatal_issue(
    tmp_path: Path,
) -> None:
    delivery = _delivery_api()
    bundle, _ = _stage_complete_bundle(tmp_path, delivery)
    output = tmp_path / "published" / "deck.html"
    installed = delivery.install_delivery_bundle(bundle, output)
    assert installed.ok, installed.report.to_dict()
    assert installed.manifest_path is not None
    manifest = json.loads(installed.manifest_path.read_text(encoding="utf-8"))
    final_entry = manifest["reports"]["final"]
    final_path = installed.manifest_path.parent / final_entry["path"]
    final_report = json.loads(final_path.read_text(encoding="utf-8"))
    final_report["issues"] = [
        {
            "code": "forged_success",
            "message": "fatal issue cannot coexist with ok=true",
            "severity": "fatal",
            "slide_id": None,
            "details": {},
        }
    ]
    _write_json(final_path, final_report)
    _refresh_entry(final_entry, final_path)
    _write_json(installed.manifest_path, manifest)

    verified = delivery.verify_delivery_bundle(output)

    assert not verified.ok
    assert "delivery_report_invalid" in verified.report.codes


@pytest.mark.parametrize(
    "mutation",
    ("missing-issues", "unknown-issue-field", "missing-details"),
)
def test_verify_rejects_report_issue_schema_drift(
    tmp_path: Path,
    mutation: str,
) -> None:
    delivery = _delivery_api()
    bundle, _ = _stage_complete_bundle(tmp_path, delivery)
    output = tmp_path / "published" / "deck.html"
    installed = delivery.install_delivery_bundle(bundle, output)
    assert installed.ok, installed.report.to_dict()
    assert installed.manifest_path is not None
    manifest = json.loads(installed.manifest_path.read_text(encoding="utf-8"))
    final_entry = manifest["reports"]["final"]
    final_path = installed.manifest_path.parent / final_entry["path"]
    final_report = json.loads(final_path.read_text(encoding="utf-8"))
    if mutation == "missing-issues":
        final_report.pop("issues")
    else:
        issue = {
            "code": "warning",
            "message": "schema probe",
            "severity": "warning",
            "slide_id": None,
            "details": {},
        }
        if mutation == "unknown-issue-field":
            issue["unexpected"] = True
        else:
            issue.pop("details")
        final_report["issues"] = [issue]
    _write_json(final_path, final_report)
    _refresh_entry(final_entry, final_path)
    _write_json(installed.manifest_path, manifest)

    verified = delivery.verify_delivery_bundle(output)

    assert not verified.ok
    assert "delivery_report_invalid" in verified.report.codes


@pytest.mark.parametrize(
    "mutation",
    ("missing-state", "hidden-state", "wrong-viewport"),
)
def test_verify_rejects_missing_or_unsafe_browser_geometry_state(
    tmp_path: Path,
    mutation: str,
) -> None:
    delivery = _delivery_api()
    bundle, _ = _stage_complete_bundle(tmp_path, delivery)
    output = tmp_path / "published" / "deck.html"
    installed = delivery.install_delivery_bundle(bundle, output)
    assert installed.ok, installed.report.to_dict()
    assert installed.manifest_path is not None
    manifest = json.loads(installed.manifest_path.read_text(encoding="utf-8"))
    browser_entry = manifest["reports"]["browser"]
    browser_path = installed.manifest_path.parent / browser_entry["path"]
    browser_report = json.loads(browser_path.read_text(encoding="utf-8"))
    measurements = browser_report["viewports"][0]["slides"][0][
        "state_measurements"
    ]
    if mutation == "missing-state":
        measurements.pop()
    elif mutation == "hidden-state":
        measurements[1]["visible"] = False
    else:
        measurements[2]["viewport"] = "1x1"
    _write_json(browser_path, browser_report)
    _refresh_entry(browser_entry, browser_path)
    _write_json(installed.manifest_path, manifest)

    verified = delivery.verify_delivery_bundle(output)

    assert not verified.ok
    assert "delivery_report_invalid" in verified.report.codes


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


def test_delivery_reopens_html_with_each_file_level_package_root(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    delivery = _delivery_api()
    calls: list[tuple[str, Path | None]] = []

    def validate_reopened(
        html_text: str,
        expected_deck=None,
        *,
        package_root: Path | None = None,
    ) -> ValidationReport:
        calls.append((html_text, package_root))
        return ValidationReport()

    monkeypatch.setattr(
        delivery,
        "validate_html_text",
        validate_reopened,
        raising=False,
    )
    monkeypatch.setattr(
        delivery,
        "_is_structured_artifact",
        lambda _html: True,
    )
    bundle, _artifact_sha256 = _stage_complete_bundle(tmp_path, delivery)
    output = tmp_path / "published" / "deck.html"

    installed = delivery.install_delivery_bundle(bundle, output)
    verified = delivery.verify_delivery_bundle(output)

    assert installed.ok, installed.report.to_dict()
    assert verified.ok, verified.report.to_dict()
    assert calls
    assert bundle.artifact_path.parent in {root for _html, root in calls}
    assert output.parent in {root for _html, root in calls}


def test_same_artifact_evidence_reuse_rejects_changed_provenance(
    tmp_path: Path,
) -> None:
    delivery = _delivery_api()
    first_root = tmp_path / "first"
    first_root.mkdir()
    first_bundle, artifact_sha256 = _stage_complete_bundle(first_root, delivery)
    output = tmp_path / "published" / "deck.html"
    first = delivery.install_delivery_bundle(first_bundle, output)
    assert first.ok, first.report.to_dict()
    assert first.manifest_path is not None
    original_html = output.read_bytes()
    original_manifest = first.manifest_path.read_bytes()

    second_root = tmp_path / "second"
    second_root.mkdir()
    source_text = "<!doctype html><html><body>旧稿来源</body></html>"
    different_input = _delivery_input(
        "old-rendered-source.html",
        source_text,
    )
    different_input["sections"][0]["slides"][0]["intent"]["implication"] = (
        "同一可见产物对应不同输入 provenance"
    )
    second_bundle, repeated_sha256 = _stage_complete_bundle(
        second_root,
        delivery,
        input_payload=different_input,
        source_text=source_text,
    )
    assert repeated_sha256 == artifact_sha256

    repeated = delivery.install_delivery_bundle(second_bundle, output)

    assert not repeated.ok
    assert "delivery_provenance_mismatch" in repeated.report.codes
    assert output.read_bytes() == original_html
    assert first.manifest_path.read_bytes() == original_manifest
    assert delivery.verify_delivery_bundle(output).ok


@pytest.mark.parametrize("mutation", ("report", "screenshot"))
def test_same_artifact_evidence_reuse_rejects_changed_report_or_screenshot(
    tmp_path: Path,
    mutation: str,
) -> None:
    delivery = _delivery_api()
    first_root = tmp_path / "first"
    first_root.mkdir()
    first_bundle, artifact_sha256 = _stage_complete_bundle(first_root, delivery)
    output = tmp_path / "published" / "deck.html"
    first = delivery.install_delivery_bundle(first_bundle, output)
    assert first.ok, first.report.to_dict()
    assert first.manifest_path is not None
    original_html = output.read_bytes()
    original_evidence = _evidence_snapshot(first.manifest_path.parent)

    second_root = tmp_path / "second"
    second_root.mkdir()
    second_bundle, repeated_sha256 = _stage_complete_bundle(second_root, delivery)
    assert repeated_sha256 == artifact_sha256
    manifest = json.loads(second_bundle.manifest_path.read_text(encoding="utf-8"))
    if mutation == "report":
        report_entry = manifest["reports"]["generate"]
        report_path = second_bundle.manifest_path.parent / report_entry["path"]
        report = json.loads(report_path.read_text(encoding="utf-8"))
        report["issues"] = [
                {
                    "code": "second_run_warning",
                    "message": "second run produced materially different evidence",
                    "severity": "warning",
                    "slide_id": None,
                    "details": {},
                }
        ]
        _write_json(report_path, report)
        _refresh_entry(report_entry, report_path)
    else:
        screenshot_entry = manifest["screenshots"][0]
        screenshot_path = (
            second_bundle.manifest_path.parent / screenshot_entry["path"]
        )
        screenshot_path.write_bytes(screenshot_path.read_bytes() + b":changed")
        _refresh_entry(screenshot_entry, screenshot_path)
    _write_json(second_bundle.manifest_path, manifest)

    repeated = delivery.install_delivery_bundle(second_bundle, output)

    assert not repeated.ok
    assert "delivery_provenance_mismatch" in repeated.report.codes
    assert output.read_bytes() == original_html
    assert _evidence_snapshot(first.manifest_path.parent) == original_evidence
    assert delivery.verify_delivery_bundle(output).ok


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


def test_verify_delivery_rejects_duplicate_media_source_pointer(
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
    assert installed.manifest_path is not None
    manifest = json.loads(installed.manifest_path.read_text(encoding="utf-8"))
    original_entry = manifest["media_sources"][0]
    original = installed.manifest_path.parent / original_entry["path"]
    duplicate = (
        installed.manifest_path.parent
        / "media-sources"
        / "999"
        / original.name
    )
    duplicate.parent.mkdir(parents=True)
    duplicate.write_bytes(original.read_bytes())
    duplicate_entry = dict(original_entry)
    duplicate_entry["path"] = duplicate.relative_to(
        installed.manifest_path.parent
    ).as_posix()
    manifest["media_sources"].append(duplicate_entry)
    _write_json(installed.manifest_path, manifest)

    verified = delivery.verify_delivery_bundle(output)

    assert not verified.ok
    assert "delivery_manifest_invalid" in verified.report.codes


def test_verify_delivery_rejects_duplicate_source_ids_for_every_scenario(
    tmp_path: Path,
) -> None:
    delivery = _delivery_api()
    bundle = _stage_meeting_bundle(tmp_path, delivery)
    output = tmp_path / "published" / "deck.html"
    installed = delivery.install_delivery_bundle(bundle, output)
    assert installed.ok, installed.report.to_dict()
    assert installed.manifest_path is not None
    manifest = json.loads(installed.manifest_path.read_text(encoding="utf-8"))
    second_entry = next(
        entry
        for entry in manifest["sources"]
        if entry["source_id"] == "second"
    )
    original = installed.manifest_path.parent / second_entry["path"]
    renamed = original.with_name("first.md")
    original.rename(renamed)
    second_entry["source_id"] = "first"
    second_entry["path"] = renamed.relative_to(
        installed.manifest_path.parent
    ).as_posix()
    _write_json(installed.manifest_path, manifest)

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
