from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import tempfile
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from kingdee_slide.delivery import (
    DeliveryResult,
    install_delivery_bundle,
    stage_delivery_bundle,
)
from kingdee_slide.io import load_structured, write_json_atomic
from kingdee_slide.pipeline import generate_file, validate_artifact_file
from kingdee_slide.source_registry import (
    require_safe_relative_source_file_name,
)
from kingdee_slide.validation.issues import Issue, ValidationReport


BrowserQARunner = Callable[..., Any]


@dataclass(frozen=True)
class ReleaseResult:
    report: ValidationReport
    output_path: Path | None = None
    manifest_path: Path | None = None
    browser_report: dict[str, Any] | None = None
    run_id: str = ""

    @property
    def ok(self) -> bool:
        return self.report.ok


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _failure(code: str, message: str, *, run_id: str = "") -> ReleaseResult:
    return ReleaseResult(
        ValidationReport((Issue(code, message),)),
        run_id=run_id,
    )


def _new_run_id() -> str:
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return f"run-{timestamp}-{uuid.uuid4().hex[:12]}"


def _source_paths_from_input(
    input_path: Path,
    explicit: Mapping[str, str | Path] | None,
    *,
    scenario_id: str,
) -> dict[str, Path]:
    payload = load_structured(input_path)
    if not isinstance(payload, Mapping):
        raise ValueError("release input root must be an object")
    registry = payload.get("source_registry")
    if not isinstance(registry, list) or not registry:
        if scenario_id == "meeting-report":
            result = {"meeting-input": input_path}
            for raw_source_id, raw_path in (explicit or {}).items():
                source_id = str(raw_source_id)
                if source_id == "meeting-input":
                    raise ValueError(
                        "explicit sources must not replace the meeting-input snapshot"
                    )
                candidate = Path(raw_path).expanduser()
                if candidate.is_symlink() or not candidate.is_file():
                    raise ValueError(
                        f"explicit meeting source is missing: {source_id}"
                    )
                result[source_id] = candidate
            return result
        raise ValueError("release input must declare source_registry")
    explicit_paths = (
        {
            str(source_id): Path(path).expanduser()
            for source_id, path in explicit.items()
        }
        if explicit is not None
        else None
    )
    registry_ids = {
        str(item.get("id", "")).strip()
        for item in registry
        if isinstance(item, Mapping)
    }
    if explicit_paths is not None and set(explicit_paths) != registry_ids:
        raise ValueError(
            "explicit source ids must exactly match source_registry ids"
        )
    result: dict[str, Path] = {}
    for item in registry:
        if not isinstance(item, Mapping):
            raise ValueError("source_registry items must be objects")
        source_id = str(item.get("id", "")).strip()
        file_name = str(item.get("file_name", "")).strip()
        expected_hash = str(item.get("sha256", "")).strip().lower()
        if not source_id or not file_name:
            raise ValueError("source_registry requires id and file_name")
        require_safe_relative_source_file_name(file_name)
        if source_id in result:
            raise ValueError(f"source_registry id is duplicated: {source_id}")
        candidate = (
            explicit_paths[source_id]
            if explicit_paths is not None
            else Path(file_name).expanduser()
        )
        if explicit_paths is None and not candidate.is_absolute():
            candidate = input_path.parent / candidate
        if candidate.is_symlink() or not candidate.is_file():
            raise ValueError(f"registered source is missing: {source_id}")
        actual_hash = _sha256(candidate)
        if expected_hash != actual_hash:
            raise ValueError(f"registered source hash mismatch: {source_id}")
        result[source_id] = candidate
    return result


def _declared_source_hashes(input_path: Path) -> dict[str, str]:
    payload = load_structured(input_path)
    if not isinstance(payload, Mapping):
        raise ValueError("release input root must be an object")
    registry = payload.get("source_registry")
    if not isinstance(registry, list):
        return {}
    return {
        str(item.get("id", "")).strip(): str(item.get("sha256", "")).strip().lower()
        for item in registry
        if isinstance(item, Mapping) and str(item.get("id", "")).strip()
    }


def _copy_verified_snapshot(
    source: Path,
    target: Path,
    *,
    expected_sha256: str,
) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(
        source,
        os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0),
    )
    with os.fdopen(descriptor, "rb") as source_handle:
        if not stat.S_ISREG(os.fstat(source_handle.fileno()).st_mode):
            raise ValueError(f"source snapshot is not a regular file: {source.name}")
        with target.open("xb") as target_handle:
            shutil.copyfileobj(source_handle, target_handle)
            target_handle.flush()
            os.fsync(target_handle.fileno())
    if _sha256(target) != expected_sha256:
        raise ValueError(f"source changed while snapshotting: {source.name}")
    return target


def _snapshot_sources(
    stage_root: Path,
    sources: Mapping[str, Path],
    declared_hashes: Mapping[str, str],
) -> dict[str, Path]:
    snapshots: dict[str, Path] = {}
    for index, (source_id, source) in enumerate(sources.items(), start=1):
        expected_hash = declared_hashes.get(source_id) or _sha256(source)
        target = (
            stage_root
            / "source-snapshots"
            / f"source-{index:03d}"
            / source.name
        )
        snapshots[source_id] = _copy_verified_snapshot(
            source,
            target,
            expected_sha256=expected_hash,
        )
    return snapshots


def _browser_payload(result: Any) -> dict[str, Any]:
    if hasattr(result, "to_dict"):
        payload = result.to_dict()
        if isinstance(payload, dict):
            return payload
    raise ValueError("browser QA runner must return a serializable full report")


def _bind_report(
    path: Path,
    *,
    run_id: str,
    artifact_sha256: str,
) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"report root must be an object: {path.name}")
    evidence = payload.get("evidence")
    if not isinstance(evidence, dict):
        evidence = {}
        payload["evidence"] = evidence
    evidence["run_id"] = run_id
    evidence["artifact_sha256"] = artifact_sha256
    write_json_atomic(path, payload)
    return payload


def generate_release(
    scenario_id: str,
    input_path: str | Path,
    output_path: str | Path,
    *,
    source_paths: Mapping[str, str | Path] | None = None,
    browser_qa_runner: BrowserQARunner | None = None,
    run_id: str | None = None,
) -> ReleaseResult:
    """Generate, prove, and atomically install a production delivery.

    Every mutable operation before ``install_delivery_bundle`` targets a staging
    directory beside the final output. The final HTML remains untouched unless
    all three reports, canonical screenshots, source files, and the manifest
    have already passed their integrity checks.
    """

    source = Path(input_path).expanduser()
    output = Path(output_path).expanduser()
    current_run_id = run_id or _new_run_id()
    if source.resolve(strict=False) == output.resolve(strict=False):
        return _failure(
            "delivery_path_invalid",
            "input and output paths must not alias",
            run_id=current_run_id,
        )
    try:
        input_sha256 = _sha256(source)
        registered_sources = _source_paths_from_input(
            source,
            source_paths,
            scenario_id=scenario_id,
        )
        declared_source_hashes = _declared_source_hashes(source)
        if browser_qa_runner is None:
            from kingdee_slide.validation.browser import run_browser_qa

            browser_qa_runner = run_browser_qa
        output.parent.mkdir(parents=True, exist_ok=True)
        stage_root = Path(
            tempfile.mkdtemp(
                prefix=f".{output.stem}.release-",
                dir=output.parent,
            )
        )
    except (OSError, ValueError, TypeError) as exc:
        return _failure(
            "delivery_input_invalid",
            f"cannot prepare release input: {exc}",
            run_id=current_run_id,
        )

    try:
        input_suffix = source.suffix if source.suffix else ".data"
        input_snapshot = _copy_verified_snapshot(
            source,
            stage_root / f"input-snapshot{input_suffix}",
            expected_sha256=input_sha256,
        )
        registered_source_snapshots = _snapshot_sources(
            stage_root,
            registered_sources,
            declared_source_hashes,
        )
        staged_artifact = stage_root / output.name
        generate_report_path = stage_root / "generate-report.json"
        browser_report_path = stage_root / "browser-report.json"
        final_report_path = stage_root / "final-report.json"
        screenshots_root = stage_root / "screenshots"
        latest_browser_result: Any = None

        def audited_browser(path: Path) -> Any:
            nonlocal latest_browser_result
            if screenshots_root.exists():
                shutil.rmtree(screenshots_root)
            browser_report_path.unlink(missing_ok=True)
            latest_browser_result = browser_qa_runner(
                path,
                work_dir=screenshots_root,
                report_path=browser_report_path,
            )
            payload = _browser_payload(latest_browser_result)
            if not browser_report_path.is_file():
                write_json_atomic(browser_report_path, payload)
            return latest_browser_result

        generated = generate_file(
            scenario_id,
            input_snapshot,
            staged_artifact,
            strict=True,
            report_path=generate_report_path,
            media_source_root=source.parent,
            browser_runner=audited_browser,
        )
        if not generated.ok:
            return ReleaseResult(
                generated.report,
                browser_report=(
                    _browser_payload(latest_browser_result)
                    if latest_browser_result is not None
                    else None
                ),
                run_id=current_run_id,
            )
        if latest_browser_result is None or not browser_report_path.is_file():
            return _failure(
                "browser_evidence_missing",
                "production generation did not preserve a full Browser QA report",
                run_id=current_run_id,
            )

        final_validation = validate_artifact_file(
            staged_artifact,
            strict=True,
            report_path=final_report_path,
            browser_runner=lambda _: latest_browser_result,
        )
        if not final_validation.ok:
            return ReleaseResult(
                final_validation.report,
                browser_report=_browser_payload(latest_browser_result),
                run_id=current_run_id,
            )
        if _sha256(source) != input_sha256:
            return _failure(
                "delivery_input_changed",
                "release input changed while generation was running",
                run_id=current_run_id,
            )

        artifact_sha256 = _sha256(staged_artifact)
        generate_payload = _bind_report(
            generate_report_path,
            run_id=current_run_id,
            artifact_sha256=artifact_sha256,
        )
        browser_payload = _bind_report(
            browser_report_path,
            run_id=current_run_id,
            artifact_sha256=artifact_sha256,
        )
        final_payload = _bind_report(
            final_report_path,
            run_id=current_run_id,
            artifact_sha256=artifact_sha256,
        )
        if not all(
            payload.get("ok") is True
            for payload in (generate_payload, browser_payload, final_payload)
        ):
            return _failure(
                "delivery_report_invalid",
                "all release reports must have ok=true",
                run_id=current_run_id,
            )
        screenshot_paths = tuple(
            Path(path) for path in browser_payload.get("screenshots", ())
        )
        bundle = stage_delivery_bundle(
            stage_root=stage_root / "bundle",
            artifact_path=staged_artifact,
            input_path=input_snapshot,
            source_paths=registered_source_snapshots,
            report_paths={
                "generate": generate_report_path,
                "browser": browser_report_path,
                "final": final_report_path,
            },
            screenshot_paths=screenshot_paths,
            run_id=current_run_id,
            media_source_root=source.parent,
        )
        installed: DeliveryResult = install_delivery_bundle(bundle, output)
        if not installed.ok:
            return ReleaseResult(
                installed.report,
                browser_report=browser_payload,
                run_id=current_run_id,
            )
        if installed.manifest_path is None:
            return _failure(
                "delivery_manifest_missing",
                "installed delivery did not return its evidence manifest",
                run_id=current_run_id,
            )
        installed_manifest = json.loads(
            installed.manifest_path.read_text(encoding="utf-8")
        )
        installed_browser_entry = installed_manifest["reports"]["browser"]
        installed_browser_path = (
            installed.manifest_path.parent
            / installed_browser_entry["path"]
        )
        installed_browser_payload = json.loads(
            installed_browser_path.read_text(encoding="utf-8")
        )
        return ReleaseResult(
            installed.report,
            output_path=installed.output_path,
            manifest_path=installed.manifest_path,
            browser_report=installed_browser_payload,
            run_id=installed.run_id,
        )
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        json.JSONDecodeError,
    ) as exc:
        return _failure(
            "delivery_release_error",
            f"release generation failed: {exc}",
            run_id=current_run_id,
        )
    finally:
        shutil.rmtree(stage_root, ignore_errors=True)
