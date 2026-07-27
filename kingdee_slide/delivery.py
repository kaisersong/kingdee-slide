from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import shutil
import tempfile
from collections.abc import Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from bs4 import BeautifulSoup

from kingdee_slide.io import write_json_atomic
from kingdee_slide.validation.browser import BrowserRuntimeResult, DEFAULT_VIEWPORTS
from kingdee_slide.validation.issues import Issue, ValidationReport


MANIFEST_NAME = "delivery-manifest.json"
REQUIRED_REPORTS = frozenset({"generate", "browser", "final"})
SAFE_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\Z")


@dataclass(frozen=True)
class DeliveryBundle:
    stage_root: Path
    artifact_path: Path
    manifest_path: Path
    artifact_sha256: str
    run_id: str


@dataclass(frozen=True)
class DeliveryResult:
    report: ValidationReport
    output_path: Path | None = None
    manifest_path: Path | None = None

    @property
    def ok(self) -> bool:
        return self.report.ok


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _require_regular_file(path: str | Path, label: str) -> Path:
    candidate = Path(path).expanduser()
    if candidate.is_symlink() or not candidate.is_file():
        raise ValueError(f"{label} must be a regular file: {candidate}")
    if candidate.stat().st_size <= 0:
        raise ValueError(f"{label} must not be empty: {candidate}")
    return candidate


def _safe_name(value: str, label: str) -> str:
    if not isinstance(value, str) or not SAFE_NAME_RE.fullmatch(value):
        raise ValueError(f"{label} contains unsafe characters: {value!r}")
    if value in {".", ".."}:
        raise ValueError(f"{label} must not be a path segment")
    return value


def _copy_file(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    with source.open("rb") as source_handle, target.open("xb") as target_handle:
        shutil.copyfileobj(source_handle, target_handle)
        target_handle.flush()
        os.fsync(target_handle.fileno())


def _entry(
    file_path: Path,
    relative_path: str,
    *,
    run_id: str,
    artifact_sha256: str,
    **metadata: Any,
) -> dict[str, Any]:
    return {
        "path": relative_path,
        "sha256": _sha256(file_path),
        "bytes": file_path.stat().st_size,
        "run_id": run_id,
        "artifact_sha256": artifact_sha256,
        **metadata,
    }


def _load_json_object(path: Path, label: str) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"{label} must be valid UTF-8 JSON: {path}") from exc
    if not isinstance(payload, dict):
        raise ValueError(f"{label} root must be an object: {path}")
    return payload


def _artifact_slide_ids(path: Path) -> tuple[str, ...]:
    try:
        soup = BeautifulSoup(path.read_text(encoding="utf-8"), "html.parser")
    except (OSError, UnicodeDecodeError) as exc:
        raise ValueError(f"artifact must be readable UTF-8 HTML: {path}") from exc
    slide_ids = tuple(
        str(slide.get("id", "")).strip()
        for slide in soup.select("section.slide")
    )
    if not slide_ids or any(not slide_id for slide_id in slide_ids):
        raise ValueError("artifact must contain identified section.slide elements")
    if len(set(slide_ids)) != len(slide_ids):
        raise ValueError("artifact slide ids must be unique")
    return slide_ids


def _validate_report_payload(
    payload: dict[str, Any],
    *,
    name: str,
    run_id: str,
    artifact_sha256: str,
    expected_slide_ids: tuple[str, ...] = (),
) -> None:
    if payload.get("ok") is not True:
        raise ValueError(f"{name} report must have ok=true")
    evidence = payload.get("evidence")
    if not isinstance(evidence, dict):
        raise ValueError(f"{name} report must contain evidence")
    if evidence.get("run_id") != run_id:
        raise ValueError(f"{name} report run_id does not match delivery")
    if evidence.get("artifact_sha256") != artifact_sha256:
        raise ValueError(f"{name} report artifact hash does not match delivery")
    if name != "browser":
        return
    viewports = payload.get("viewports")
    if (
        not isinstance(viewports, list)
        or len(viewports) != len(DEFAULT_VIEWPORTS)
        or not all(isinstance(item, dict) for item in viewports)
    ):
        raise ValueError("browser report must contain all canonical viewports")
    actual_viewports = {
        (item.get("width"), item.get("height"))
        for item in viewports
    }
    if actual_viewports != set(DEFAULT_VIEWPORTS):
        raise ValueError("browser report must contain all canonical viewports")
    expected_runtime_fields = set(BrowserRuntimeResult().to_dict())

    def require_runtime(value: Any, label: str) -> None:
        if (
            not isinstance(value, dict)
            or set(value) != expected_runtime_fields
            or not all(isinstance(result, bool) and result for result in value.values())
        ):
            raise ValueError(f"browser report {label} runtime results are incomplete")

    require_runtime(payload.get("runtime"), "aggregate")
    for viewport in viewports:
        require_runtime(viewport.get("runtime"), "viewport")
        slides = viewport.get("slides")
        slide_ids = (
            tuple(item.get("slide_id") for item in slides)
            if isinstance(slides, list)
            and all(isinstance(item, dict) for item in slides)
            else ()
        )
        if slide_ids != expected_slide_ids:
            raise ValueError("browser report slides do not match artifact")
    screenshots = payload.get("screenshots")
    expected_names = {
        f"{width}x{height}-slide-{index:02d}.png"
        for width, height in DEFAULT_VIEWPORTS
        for index in range(1, len(expected_slide_ids) + 1)
    }
    actual_names = (
        {Path(item).name for item in screenshots}
        if isinstance(screenshots, list)
        and len(screenshots) == len(expected_names)
        and all(isinstance(item, str) for item in screenshots)
        and len({Path(item).name for item in screenshots}) == len(screenshots)
        else set()
    )
    if actual_names != expected_names:
        raise ValueError(
            "browser report screenshots must cover every viewport and slide"
        )


def _prepare_stage_root(stage_root: str | Path) -> Path:
    root = Path(stage_root).expanduser()
    if root.is_symlink() or (root.exists() and not root.is_dir()):
        raise ValueError(f"stage root must be a normal directory: {root}")
    if root.exists() and any(root.iterdir()):
        raise ValueError(f"stage root must be empty: {root}")
    root.mkdir(parents=True, exist_ok=True)
    return root


def stage_delivery_bundle(
    *,
    stage_root: str | Path,
    artifact_path: str | Path,
    input_path: str | Path,
    source_paths: Mapping[str, str | Path],
    report_paths: Mapping[str, str | Path],
    screenshot_paths: Sequence[str | Path],
    run_id: str,
) -> DeliveryBundle:
    """Create a self-verifying delivery tree without touching the final output."""

    if not isinstance(run_id, str) or not run_id.strip():
        raise ValueError("run_id must be a non-empty string")
    artifact_source = _require_regular_file(artifact_path, "artifact")
    input_source = _require_regular_file(input_path, "input")
    if not source_paths:
        raise ValueError("at least one source file is required")
    if set(report_paths) != REQUIRED_REPORTS:
        raise ValueError("generate, browser, and final reports are required")
    if not screenshot_paths:
        raise ValueError("at least one screenshot is required")

    artifact_sha256 = _sha256(artifact_source)
    expected_slide_ids = _artifact_slide_ids(artifact_source)
    loaded_reports: dict[str, tuple[Path, dict[str, Any]]] = {}
    for raw_name, raw_path in report_paths.items():
        name = _safe_name(raw_name, "report name")
        report_source = _require_regular_file(raw_path, f"{name} report")
        report_payload = _load_json_object(report_source, f"{name} report")
        _validate_report_payload(
            report_payload,
            name=name,
            run_id=run_id,
            artifact_sha256=artifact_sha256,
            expected_slide_ids=expected_slide_ids,
        )
        loaded_reports[name] = (report_source, report_payload)

    browser_screenshots = loaded_reports["browser"][1].get("screenshots")
    if not isinstance(browser_screenshots, list) or not all(
        isinstance(item, str) for item in browser_screenshots
    ):
        raise ValueError("browser report must list its screenshots")
    screenshot_sources = [
        _require_regular_file(path, "screenshot") for path in screenshot_paths
    ]
    screenshot_names = [path.name for path in screenshot_sources]
    if len(set(screenshot_names)) != len(screenshot_names):
        raise ValueError("screenshot file names must be unique")
    reported_names = {Path(item).name for item in browser_screenshots}
    if reported_names != set(screenshot_names):
        raise ValueError("browser report screenshots do not match delivered screenshots")

    root = _prepare_stage_root(stage_root)
    staged_artifact = root / artifact_source.name
    _copy_file(artifact_source, staged_artifact)
    evidence_root = (
        root
        / f"{artifact_source.stem}.evidence"
        / artifact_sha256
    )
    evidence_root.mkdir(parents=True)

    input_suffix = input_source.suffix if input_source.suffix else ".data"
    staged_input = evidence_root / f"input{input_suffix}"
    _copy_file(input_source, staged_input)
    input_entry = _entry(
        staged_input,
        staged_input.name,
        run_id=run_id,
        artifact_sha256=artifact_sha256,
        role="input",
    )

    source_entries: list[dict[str, Any]] = []
    for raw_source_id, raw_source_path in source_paths.items():
        source_id = _safe_name(raw_source_id, "source id")
        source = _require_regular_file(raw_source_path, f"source {source_id}")
        suffix = source.suffix if source.suffix else ".data"
        staged_source = evidence_root / "sources" / f"{source_id}{suffix}"
        _copy_file(source, staged_source)
        source_entries.append(
            _entry(
                staged_source,
                staged_source.relative_to(evidence_root).as_posix(),
                run_id=run_id,
                artifact_sha256=artifact_sha256,
                role="source",
                source_id=source_id,
                file_name=source.name,
            )
        )

    report_entries: dict[str, dict[str, Any]] = {}
    for name in sorted(loaded_reports):
        report_source, _ = loaded_reports[name]
        staged_report = evidence_root / f"{name}-report.json"
        _copy_file(report_source, staged_report)
        report_entries[name] = _entry(
            staged_report,
            staged_report.name,
            run_id=run_id,
            artifact_sha256=artifact_sha256,
            role="report",
            report=name,
        )

    screenshot_entries: list[dict[str, Any]] = []
    for source in screenshot_sources:
        staged_screenshot = evidence_root / "screenshots" / source.name
        _copy_file(source, staged_screenshot)
        screenshot_entries.append(
            _entry(
                staged_screenshot,
                staged_screenshot.relative_to(evidence_root).as_posix(),
                run_id=run_id,
                artifact_sha256=artifact_sha256,
                role="screenshot",
            )
        )

    html = staged_artifact.read_text(encoding="utf-8")
    body = BeautifulSoup(html, "html.parser").body
    manifest = {
        "schema_version": 1,
        "run_id": run_id,
        "artifact_sha256": artifact_sha256,
        "scenario": str(body.get("data-scenario", "")) if body else "",
        "deck_id": str(body.get("data-deck-id", "")) if body else "",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "viewports": [
            {"width": width, "height": height} for width, height in DEFAULT_VIEWPORTS
        ],
        "artifact": _entry(
            staged_artifact,
            f"../../{staged_artifact.name}",
            run_id=run_id,
            artifact_sha256=artifact_sha256,
            role="artifact",
        ),
        "input": input_entry,
        "sources": source_entries,
        "reports": report_entries,
        "screenshots": screenshot_entries,
    }
    manifest_path = evidence_root / MANIFEST_NAME
    write_json_atomic(manifest_path, manifest)
    return DeliveryBundle(
        stage_root=root,
        artifact_path=staged_artifact,
        manifest_path=manifest_path,
        artifact_sha256=artifact_sha256,
        run_id=run_id,
    )


def _issue(code: str, message: str) -> ValidationReport:
    return ValidationReport((Issue(code, message),))


def _failure(code: str, message: str) -> DeliveryResult:
    return DeliveryResult(_issue(code, message))


def _entries(payload: dict[str, Any]) -> list[tuple[str, Any]]:
    entries: list[tuple[str, Any]] = [
        ("artifact", payload.get("artifact")),
        ("input", payload.get("input")),
    ]
    sources = payload.get("sources")
    if isinstance(sources, list):
        entries.extend(("source", entry) for entry in sources)
    else:
        entries.append(("source", sources))
    reports = payload.get("reports")
    if isinstance(reports, dict):
        entries.extend((f"report:{name}", entry) for name, entry in reports.items())
    else:
        entries.append(("report", reports))
    screenshots = payload.get("screenshots")
    if isinstance(screenshots, list):
        entries.extend(("screenshot", entry) for entry in screenshots)
    else:
        entries.append(("screenshot", screenshots))
    return entries


def _resolve_entry_path(
    manifest_root: Path,
    entry: dict[str, Any],
    *,
    role: str,
    artifact_path: Path,
    expected_artifact_path: Path,
) -> tuple[Path | None, ValidationReport]:
    raw_path = entry.get("path")
    if not isinstance(raw_path, str) or not raw_path or Path(raw_path).is_absolute():
        return None, _issue("delivery_path_invalid", f"{role} path is not relative")
    candidate = (manifest_root / raw_path).resolve(strict=False)
    if role == "artifact":
        if candidate != expected_artifact_path.resolve(strict=False):
            return None, _issue(
                "delivery_path_invalid",
                "manifest artifact path does not resolve to the delivered HTML",
            )
        return artifact_path, ValidationReport()
    try:
        candidate.relative_to(manifest_root.resolve(strict=False))
    except ValueError:
        return None, _issue(
            "delivery_path_invalid",
            f"{role} path escapes the evidence directory",
        )
    return candidate, ValidationReport()


def _verify_manifest(
    manifest_path: Path,
    artifact_path: Path,
    *,
    expected_artifact_path: Path | None = None,
) -> ValidationReport:
    try:
        payload = _load_json_object(manifest_path, "delivery manifest")
    except ValueError as exc:
        return _issue("delivery_manifest_invalid", str(exc))

    run_id = payload.get("run_id")
    artifact_sha256 = payload.get("artifact_sha256")
    if not isinstance(run_id, str) or not run_id:
        return _issue("delivery_manifest_invalid", "manifest run_id is missing")
    if (
        not isinstance(artifact_sha256, str)
        or len(artifact_sha256) != 64
        or any(character not in "0123456789abcdef" for character in artifact_sha256)
    ):
        return _issue("delivery_manifest_invalid", "manifest artifact hash is invalid")
    reports = payload.get("reports")
    if not isinstance(reports, dict) or set(reports) != REQUIRED_REPORTS:
        return _issue(
            "delivery_manifest_invalid",
            "manifest must contain generate, browser, and final reports",
        )
    if not isinstance(payload.get("sources"), list) or not payload["sources"]:
        return _issue("delivery_manifest_invalid", "manifest sources are missing")
    if not isinstance(payload.get("screenshots"), list) or not payload["screenshots"]:
        return _issue("delivery_manifest_invalid", "manifest screenshots are missing")

    try:
        expected_slide_ids = _artifact_slide_ids(artifact_path)
        report = ValidationReport()
    except ValueError as exc:
        expected_slide_ids = ()
        report = _issue("delivery_artifact_invalid", str(exc))
    for role, raw_entry in _entries(payload):
        if not isinstance(raw_entry, dict):
            report = report.merge(
                _issue("delivery_manifest_invalid", f"{role} entry is invalid")
            )
            continue
        if (
            raw_entry.get("run_id") != run_id
            or raw_entry.get("artifact_sha256") != artifact_sha256
        ):
            report = report.merge(
                _issue(
                    "delivery_binding_mismatch",
                    f"{role} is not bound to the manifest run and artifact",
                )
            )
        candidate, path_report = _resolve_entry_path(
            manifest_path.parent,
            raw_entry,
            role="artifact" if role == "artifact" else role,
            artifact_path=artifact_path,
            expected_artifact_path=expected_artifact_path or artifact_path,
        )
        report = report.merge(path_report)
        if candidate is None:
            continue
        if candidate.is_symlink() or not candidate.is_file():
            report = report.merge(
                _issue("delivery_file_missing", f"{role} file is missing")
            )
            continue
        expected_bytes = raw_entry.get("bytes")
        expected_sha256 = raw_entry.get("sha256")
        if expected_bytes != candidate.stat().st_size or expected_sha256 != _sha256(
            candidate
        ):
            report = report.merge(
                _issue("delivery_hash_mismatch", f"{role} file hash does not match")
            )
            continue
        if role.startswith("report:"):
            name = role.partition(":")[2]
            try:
                report_payload = _load_json_object(candidate, f"{name} report")
                _validate_report_payload(
                    report_payload,
                    name=name,
                    run_id=run_id,
                    artifact_sha256=artifact_sha256,
                    expected_slide_ids=expected_slide_ids,
                )
            except ValueError as exc:
                report = report.merge(
                    _issue("delivery_report_invalid", str(exc))
                )
    if artifact_path.is_file() and _sha256(artifact_path) != artifact_sha256:
        report = report.merge(
            _issue(
                "delivery_artifact_hash_mismatch",
                "delivered HTML does not match the manifest artifact hash",
            )
        )
    return report


@contextmanager
def _delivery_lock(output: Path):
    lock_root = Path(tempfile.gettempdir()) / f"kingdee-slide-locks-{os.getuid()}"
    lock_root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if (
        lock_root.is_symlink()
        or not lock_root.is_dir()
        or lock_root.stat().st_uid != os.getuid()
    ):
        raise OSError("delivery lock directory is unsafe")
    lock_key = hashlib.sha256(
        os.fsencode(str(output.resolve(strict=False)))
    ).hexdigest()
    lock_path = lock_root / f"{lock_key}.delivery.lock"
    flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(lock_path, flags, 0o600)
    with os.fdopen(descriptor, "a+b") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _fsync_directory(path: Path) -> None:
    descriptor = os.open(path, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def install_delivery_bundle(
    bundle: DeliveryBundle,
    output_path: str | Path,
) -> DeliveryResult:
    """Install evidence first and atomically replace the HTML as the commit point."""

    output = Path(output_path).expanduser()
    if output.name in {"", ".", ".."}:
        return _failure("delivery_path_invalid", "output path is invalid")
    if output.resolve(strict=False) == bundle.artifact_path.resolve(strict=False):
        return _failure(
            "delivery_path_invalid",
            "output must not alias the staged artifact",
        )
    try:
        output.parent.mkdir(parents=True, exist_ok=True)
        with _delivery_lock(output):
            if output.is_symlink() or (output.exists() and not output.is_file()):
                return _failure(
                    "delivery_path_invalid",
                    "output HTML must be a regular file",
                )
            sidecar = output.parent / f"{output.stem}.evidence"
            if sidecar.is_symlink() or (sidecar.exists() and not sidecar.is_dir()):
                return _failure(
                    "delivery_path_invalid",
                    "evidence target must be a normal directory",
                )
            staged_report = _verify_manifest(
                bundle.manifest_path,
                bundle.artifact_path,
            )
            if not staged_report.ok:
                return DeliveryResult(staged_report)

            sidecar.mkdir(parents=True, exist_ok=True)
            final_evidence = sidecar / bundle.artifact_sha256
            evidence_installed = False
            evidence_temporary = Path(
                tempfile.mkdtemp(
                    prefix=f".{bundle.artifact_sha256}.",
                    dir=sidecar,
                )
            )
            html_temporary: Path | None = None
            backup: Path | None = None
            html_committed = False
            retain_backup = False
            try:
                shutil.copytree(
                    bundle.manifest_path.parent,
                    evidence_temporary,
                    dirs_exist_ok=True,
                )
                installed_manifest = evidence_temporary / MANIFEST_NAME
                payload = _load_json_object(installed_manifest, "delivery manifest")
                payload["artifact"]["path"] = f"../../{output.name}"
                write_json_atomic(installed_manifest, payload)
                prepared_report = _verify_manifest(
                    installed_manifest,
                    bundle.artifact_path,
                    expected_artifact_path=output,
                )
                if not prepared_report.ok:
                    return DeliveryResult(prepared_report)

                if final_evidence.exists() or final_evidence.is_symlink():
                    if final_evidence.is_symlink() or not final_evidence.is_dir():
                        return _failure(
                            "delivery_evidence_collision",
                            "content-addressed evidence target is unsafe",
                        )
                    try:
                        existing_payload = _load_json_object(
                            final_evidence / MANIFEST_NAME,
                            "existing delivery manifest",
                        )
                    except ValueError:
                        return _failure(
                            "delivery_evidence_collision",
                            "existing evidence manifest is invalid",
                        )
                    if existing_payload != payload:
                        return _failure(
                            "delivery_evidence_collision",
                            "artifact hash is already bound to different evidence",
                        )
                    existing_report = _verify_manifest(
                        final_evidence / MANIFEST_NAME,
                        bundle.artifact_path,
                        expected_artifact_path=output,
                    )
                    if not existing_report.ok:
                        return _failure(
                            "delivery_evidence_collision",
                            "existing evidence does not match the staged bundle",
                        )
                else:
                    os.replace(evidence_temporary, final_evidence)
                    evidence_installed = True
                    _fsync_directory(sidecar)

                descriptor, temporary_name = tempfile.mkstemp(
                    prefix=f".{output.name}.",
                    suffix=".delivery.tmp",
                    dir=output.parent,
                )
                os.close(descriptor)
                html_temporary = Path(temporary_name)
                shutil.copyfile(bundle.artifact_path, html_temporary)
                with html_temporary.open("rb") as handle:
                    os.fsync(handle.fileno())
                if output.exists():
                    descriptor, backup_name = tempfile.mkstemp(
                        prefix=f".{output.name}.",
                        suffix=".delivery.backup",
                        dir=output.parent,
                    )
                    os.close(descriptor)
                    backup = Path(backup_name)
                    shutil.copy2(output, backup)
                os.replace(html_temporary, output)
                html_temporary = None
                html_committed = True
                _fsync_directory(output.parent)

                final_manifest = final_evidence / MANIFEST_NAME
                installed_result = verify_delivery_bundle(output)
                if not installed_result.ok:
                    if backup is not None:
                        os.replace(backup, output)
                        backup = None
                    else:
                        output.unlink(missing_ok=True)
                    html_committed = False
                    if evidence_installed:
                        shutil.rmtree(final_evidence, ignore_errors=True)
                    return installed_result
                return DeliveryResult(
                    installed_result.report,
                    output,
                    final_manifest,
                )
            except (OSError, ValueError, TypeError, KeyError):
                if html_committed:
                    try:
                        if backup is not None:
                            os.replace(backup, output)
                            backup = None
                        else:
                            output.unlink(missing_ok=True)
                        html_committed = False
                        _fsync_directory(output.parent)
                    except OSError:
                        retain_backup = True
                if not html_committed and evidence_installed:
                    shutil.rmtree(final_evidence, ignore_errors=True)
                raise
            finally:
                if html_temporary is not None:
                    html_temporary.unlink(missing_ok=True)
                if backup is not None and not retain_backup:
                    backup.unlink(missing_ok=True)
                if evidence_temporary.exists():
                    shutil.rmtree(evidence_temporary, ignore_errors=True)
                if not html_committed and evidence_installed and final_evidence.exists():
                    shutil.rmtree(final_evidence, ignore_errors=True)
                try:
                    sidecar.rmdir()
                except OSError:
                    pass
    except (OSError, ValueError, TypeError, KeyError) as exc:
        return _failure(
            "delivery_publish_error",
            f"cannot publish delivery bundle: {exc}",
        )


def verify_delivery_bundle(output_path: str | Path) -> DeliveryResult:
    """Verify the installed HTML and every file named by its evidence manifest."""

    output = Path(output_path).expanduser()
    if output.is_symlink() or not output.is_file():
        return _failure(
            "delivery_file_missing",
            f"delivered HTML is missing: {output}",
        )
    try:
        artifact_sha256 = _sha256(output)
    except OSError as exc:
        return _failure(
            "delivery_file_missing",
            f"cannot read delivered HTML: {exc}",
        )
    manifest_path = (
        output.parent
        / f"{output.stem}.evidence"
        / artifact_sha256
        / MANIFEST_NAME
    )
    if manifest_path.is_symlink() or not manifest_path.is_file():
        return _failure(
            "delivery_manifest_missing",
            f"delivery manifest is missing: {manifest_path}",
        )
    report = _verify_manifest(manifest_path, output)
    return DeliveryResult(
        report,
        output if report.ok else None,
        manifest_path,
    )
