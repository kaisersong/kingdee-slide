from __future__ import annotations

import copy
import fcntl
import hashlib
import json
import os
import re
import shutil
import tempfile
from collections.abc import Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import urlsplit

from bs4 import BeautifulSoup

from kingdee_slide.io import load_structured, write_json_atomic
from kingdee_slide.ir import KingdeeDeck
from kingdee_slide.media import (
    parse_manifest_reference,
    prepare_media_input,
    validate_media_package,
)
from kingdee_slide.renderer.html import render_deck
from kingdee_slide.scenarios.standard import STANDARD_SCENARIO
from kingdee_slide.source_registry import (
    require_safe_relative_source_file_name,
)
from kingdee_slide.validation.browser import BrowserRuntimeResult, DEFAULT_VIEWPORTS
from kingdee_slide.validation.html import validate_html_text
from kingdee_slide.validation.ir import validate_deck_or_raise
from kingdee_slide.validation.issues import Issue, ValidationReport
from kingdee_slide.validation.structure import effective_layout, html_structure


MANIFEST_NAME = "delivery-manifest.json"
DELIVERY_SCHEMA_VERSION = 2
REQUIRED_REPORTS = frozenset({"generate", "browser", "final"})
SAFE_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\Z")
MANIFEST_FIELDS = frozenset(
    {
        "schema_version",
        "run_id",
        "artifact_sha256",
        "scenario",
        "deck_id",
        "generated_at",
        "viewports",
        "artifact",
        "input",
        "sources",
        "reports",
        "screenshots",
        "media",
        "media_sources",
    }
)
SUPPORTED_SCENARIOS = frozenset({"standard", "meeting-report"})
ENTRY_COMMON_FIELDS = frozenset(
    {"path", "sha256", "bytes", "run_id", "artifact_sha256", "role"}
)
ENTRY_FIELDS = {
    "artifact": ENTRY_COMMON_FIELDS,
    "input": ENTRY_COMMON_FIELDS,
    "source": ENTRY_COMMON_FIELDS | {"source_id", "file_name"},
    "report": ENTRY_COMMON_FIELDS | {"report"},
    "screenshot": ENTRY_COMMON_FIELDS,
    "media": ENTRY_COMMON_FIELDS | {"bundle_id"},
    "media_source": ENTRY_COMMON_FIELDS
    | {
        "field_pointer",
        "media_role",
        "source_name",
        "declared_value_sha256",
    },
}
ISSUE_FIELDS = frozenset(
    {"code", "message", "severity", "slide_id", "details"}
)
GEOMETRY_AUDIT_STATES = ("normal", "editing", "presenting")
STATE_MEASUREMENT_FIELDS = frozenset(
    {
        "state",
        "viewport",
        "overflow",
        "overlap",
        "safe_area_violation",
        "framed_in_viewport",
        "visible",
        "text_length",
        "collisions",
    }
)


def _is_structured_artifact(html_text: str) -> bool:
    soup = BeautifulSoup(html_text, "html.parser")
    return bool(
        soup.body
        and soup.body.get("data-kingdee-artifact") == "structured"
    )


def _validate_structured_artifact(
    html_text: str,
    package_root: Path,
) -> ValidationReport:
    if not _is_structured_artifact(html_text):
        return ValidationReport()
    return validate_html_text(
        html_text,
        package_root=package_root,
    )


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
    run_id: str = ""

    @property
    def ok(self) -> bool:
        return self.report.ok


@dataclass(frozen=True)
class _MediaSourceEvidence:
    field_pointer: str
    media_role: str
    source_name: str
    declared_value_sha256: str
    path: Path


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


def _copy_regular_tree(source: Path, target: Path, label: str) -> tuple[Path, ...]:
    if source.is_symlink() or not source.is_dir():
        raise ValueError(f"{label} must be a normal directory: {source}")
    copied: list[Path] = []
    if target.exists():
        if target.is_symlink() or not target.is_dir() or any(target.iterdir()):
            raise ValueError(f"{label} target must be an empty normal directory")
    else:
        target.mkdir(parents=True)
    for candidate in sorted(source.rglob("*")):
        relative = candidate.relative_to(source)
        if candidate.is_symlink():
            raise ValueError(f"{label} contains a symlink: {relative}")
        destination = target / relative
        if candidate.is_dir():
            destination.mkdir(parents=True, exist_ok=True)
        elif candidate.is_file():
            _copy_file(candidate, destination)
            copied.append(destination)
        else:
            raise ValueError(f"{label} contains a non-regular entry: {relative}")
    if not copied:
        raise ValueError(f"{label} must contain regular files")
    return tuple(copied)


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


def _artifact_identity(path: Path) -> tuple[str, str]:
    try:
        body = BeautifulSoup(
            path.read_text(encoding="utf-8"),
            "html.parser",
        ).body
    except (OSError, UnicodeDecodeError) as exc:
        raise ValueError(f"artifact must be readable UTF-8 HTML: {path}") from exc
    if body is None:
        raise ValueError("artifact must contain a body element")
    scenario = body.get("data-scenario")
    deck_id = body.get("data-deck-id")
    if not isinstance(scenario, str) or not scenario:
        raise ValueError("artifact must declare data-scenario")
    if not isinstance(deck_id, str) or not deck_id:
        raise ValueError("artifact must declare data-deck-id")
    return scenario, deck_id


def _artifact_media_reference(path: Path) -> tuple[str, str] | None:
    try:
        body = BeautifulSoup(
            path.read_text(encoding="utf-8"),
            "html.parser",
        ).body
    except (OSError, UnicodeDecodeError) as exc:
        raise ValueError(f"artifact must be readable UTF-8 HTML: {path}") from exc
    manifest_url = str(body.get("data-media-manifest", "")) if body else ""
    return parse_manifest_reference(manifest_url) if manifest_url else None


def _media_failure_message(report: ValidationReport) -> str:
    return "; ".join(
        f"{issue.code}: {issue.message}" for issue in report.issues
    )


def _json_pointer(tokens: Sequence[str | int]) -> str:
    return "/" + "/".join(
        str(token).replace("~", "~0").replace("/", "~1")
        for token in tokens
    )


def _media_source_specs(
    raw: Mapping[str, Any],
) -> tuple[tuple[str, str, str, str], ...]:
    specs: list[tuple[str, str, str, str]] = []

    def add(
        data: Mapping[str, Any],
        path: tuple[str | int, ...],
        field: str,
        role: str,
    ) -> None:
        value = data.get(field)
        if not isinstance(value, str) or not value.strip():
            return
        normalized = value.replace("\\", "/")
        source_name = PurePosixPath(normalized).name
        specs.append(
            (_json_pointer((*path, field)), role, value, source_name)
        )

    def visit(value: Any, path: tuple[str | int, ...] = ()) -> None:
        if isinstance(value, Mapping):
            kind = value.get("kind")
            data = value.get("data")
            if kind == "image" and isinstance(data, Mapping):
                add(data, (*path, "data"), "file", "image")
                return
            if kind == "video" and isinstance(data, Mapping):
                add(data, (*path, "data"), "file", "video")
                add(data, (*path, "data"), "poster_file", "poster")
                add(data, (*path, "data"), "captions_file", "captions")
                return
            for key, nested in value.items():
                visit(nested, (*path, str(key)))
        elif isinstance(value, list):
            for index, nested in enumerate(value):
                visit(nested, (*path, index))

    visit(raw)
    return tuple(specs)


def _resolved_media_sources(
    raw: Mapping[str, Any],
    *,
    source_root: Path,
    evidence: Sequence[_MediaSourceEvidence] | None = None,
) -> tuple[_MediaSourceEvidence, ...]:
    specs = _media_source_specs(raw)
    if evidence is not None:
        by_pointer = {
            item.field_pointer: item
            for item in evidence
        }
        if (
            len(by_pointer) != len(evidence)
            or set(by_pointer) != {pointer for pointer, _, _, _ in specs}
        ):
            raise ValueError(
                "standard media source evidence does not match the input"
            )
        resolved: list[_MediaSourceEvidence] = []
        for pointer, role, raw_value, source_name in specs:
            item = by_pointer[pointer]
            if (
                item.media_role != role
                or item.source_name != source_name
                or item.declared_value_sha256
                != hashlib.sha256(
                    raw_value.encode("utf-8")
                ).hexdigest()
            ):
                raise ValueError(
                    "standard media source metadata does not match the input"
                )
            resolved.append(
                replace(
                    item,
                    path=_require_regular_file(
                        item.path,
                        f"media source {pointer}",
                    ),
                )
            )
        return tuple(resolved)

    resolved = []
    for pointer, role, raw_path, source_name in specs:
        candidate = Path(raw_path).expanduser()
        if not candidate.is_absolute():
            candidate = source_root / candidate
        resolved.append(
            _MediaSourceEvidence(
                pointer,
                role,
                source_name,
                hashlib.sha256(raw_path.encode("utf-8")).hexdigest(),
                _require_regular_file(
                    candidate,
                    f"media source {pointer}",
                ),
            )
        )
    return tuple(resolved)


def _set_json_pointer(
    payload: dict[str, Any],
    pointer: str,
    value: str,
) -> None:
    tokens = [
        token.replace("~1", "/").replace("~0", "~")
        for token in pointer.removeprefix("/").split("/")
    ]
    target: Any = payload
    for token in tokens[:-1]:
        target = (
            target[int(token)]
            if isinstance(target, list)
            else target[token]
        )
    final = tokens[-1]
    if isinstance(target, list):
        target[int(final)] = value
    else:
        target[final] = value


def _prepared_standard_delivery_input(
    raw: Mapping[str, Any],
    artifact_path: Path,
    *,
    media_sources: Sequence[_MediaSourceEvidence],
) -> dict[str, Any]:
    payload = copy.deepcopy(dict(raw))
    for item in media_sources:
        _set_json_pointer(payload, item.field_pointer, str(item.path))
    prepared = prepare_media_input(
        payload,
        source_root=artifact_path.parent,
        output_root=artifact_path.parent,
        output_name=artifact_path.name,
    )
    actual_reference = _artifact_media_reference(artifact_path)
    if prepared.bundle is None:
        if actual_reference is not None:
            raise ValueError(
                "artifact media package does not match the standard input"
            )
        return prepared.payload
    expected_reference = (
        prepared.bundle.sidecar_name,
        prepared.bundle.bundle_id,
    )
    if actual_reference != expected_reference:
        raise ValueError(
            "artifact media package does not match the standard input"
        )
    actual_manifest = _load_json_object(
        (
            artifact_path.parent
            / prepared.bundle.sidecar_name
            / prepared.bundle.bundle_id
            / "media-manifest.json"
        ),
        "artifact media manifest",
    )
    if actual_manifest != prepared.bundle.manifest_payload:
        raise ValueError(
            "artifact media manifest does not match the standard input"
        )
    return prepared.payload


def _reachable_layouts(slide: Any) -> tuple[str, ...]:
    current = effective_layout(slide)
    layouts = [current]
    for _ in range(2):
        if current == "wide" and len(slide.components) > 1:
            current = "two-column"
        elif current in {"two-column", "grid"}:
            current = "stacked"
        else:
            break
        layouts.append(current)
    return tuple(layouts)


def _validate_standard_artifact_content(
    artifact_path: Path,
    deck: KingdeeDeck,
    model: Any,
) -> None:
    try:
        html_text = artifact_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ValueError("standard artifact content cannot be read") from exc
    soup = BeautifulSoup(html_text, "html.parser")
    body = soup.body
    structures = html_structure(soup.select("section.slide"))
    if body is None or len(structures) != len(deck.slides):
        raise ValueError(
            "standard artifact content does not match the planned deck"
        )
    if body.get("data-deck-id") != deck.deck_id:
        raise ValueError(
            "standard input deck_id does not match artifact"
        )
    slides = []
    for slide, structure in zip(deck.slides, structures, strict=True):
        if (
            structure["id"] != slide.id
            or structure["role"] != slide.role
            or tuple(structure["component_roles"])
            != tuple(component.kind for component in slide.components)
            or structure["layout"] not in _reachable_layouts(slide)
        ):
            raise ValueError(
                "standard artifact content does not match the planned deck"
            )
        slides.append(
            slide
            if structure["layout"] == effective_layout(slide)
            else replace(slide, layout=structure["layout"])
        )
    final_deck = replace(deck, slides=tuple(slides))
    validated = validate_deck_or_raise(
        final_deck,
        scenario=STANDARD_SCENARIO,
        model=model,
    )
    expected_html = render_deck(validated)
    expected_body = BeautifulSoup(expected_html, "html.parser").body
    if expected_body is None or body.get(
        "data-deck-sha256"
    ) != expected_body.get("data-deck-sha256"):
        raise ValueError(
            "standard artifact content digest does not match the input"
        )
    if expected_html != html_text:
        raise ValueError(
            "standard artifact content does not match the planned render"
        )


def _standard_delivery_contract(
    input_path: Path,
    artifact_path: Path,
    *,
    media_sources: Sequence[_MediaSourceEvidence] | None = None,
    media_source_root: Path | None = None,
) -> tuple[dict[str, Any], dict[str, dict[str, str]], str]:
    try:
        raw = load_structured(input_path)
        if not isinstance(raw, Mapping):
            raise ValueError("standard delivery input root must be an object")
        resolved_media = _resolved_media_sources(
            raw,
            source_root=media_source_root or input_path.parent,
            evidence=media_sources,
        )
        prepared = _prepared_standard_delivery_input(
            raw,
            artifact_path,
            media_sources=resolved_media,
        )
        model = STANDARD_SCENARIO.normalize(prepared, strict=True)
        deck = STANDARD_SCENARIO.plan(model)
        validation = STANDARD_SCENARIO.validate(model, deck)
        coverage_matrix = deck.metadata["source_trace_coverage_matrix"]
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(
            f"standard delivery input cannot produce a coverage matrix: {exc}"
        ) from exc
    if not isinstance(coverage_matrix, dict):
        raise ValueError(
            "standard delivery input must produce a coverage matrix"
        )
    if coverage_matrix.get("result") != "complete":
        raise ValueError(
            "standard delivery coverage matrix must be complete"
        )
    if not model.normalization_report.ok or not validation.ok:
        raise ValueError(
            "standard delivery input does not pass scenario validation"
        )
    _validate_standard_artifact_content(artifact_path, deck, model)
    registry = {
        entry.id: {
            "file_name": entry.file_name,
            "sha256": entry.sha256,
        }
        for entry in model.source_registry
    }
    if not registry or len(registry) != len(model.source_registry):
        raise ValueError(
            "standard delivery input must contain a unique source registry"
        )
    return coverage_matrix, registry, deck.deck_id


def _validate_report_payload(
    payload: dict[str, Any],
    *,
    name: str,
    run_id: str,
    artifact_sha256: str,
    expected_slide_ids: tuple[str, ...] = (),
    expected_viewports: tuple[tuple[int, int], ...] = tuple(DEFAULT_VIEWPORTS),
    expected_coverage_matrix: Mapping[str, Any] | None = None,
) -> None:
    issues = payload.get("issues")
    if (
        not isinstance(issues, list)
        or any(
            not isinstance(issue, Mapping)
            or set(issue) != ISSUE_FIELDS
            or not isinstance(issue.get("code"), str)
            or not issue["code"]
            or not isinstance(issue.get("message"), str)
            or not issue["message"]
            or issue.get("severity") not in {"fatal", "warning"}
            or (
                issue.get("slide_id") is not None
                and not isinstance(issue.get("slide_id"), str)
            )
            or not isinstance(issue.get("details"), dict)
            for issue in issues
        )
    ):
        raise ValueError(f"{name} report issues do not match the schema")
    has_fatal = any(issue["severity"] == "fatal" for issue in issues)
    if payload.get("ok") is not True or has_fatal:
        raise ValueError(f"{name} report must have ok=true")
    evidence = payload.get("evidence")
    if not isinstance(evidence, dict):
        raise ValueError(f"{name} report must contain evidence")
    if evidence.get("run_id") != run_id:
        raise ValueError(f"{name} report run_id does not match delivery")
    if evidence.get("artifact_sha256") != artifact_sha256:
        raise ValueError(f"{name} report artifact hash does not match delivery")
    if (
        name == "generate"
        and expected_coverage_matrix is not None
        and evidence.get("source_trace_coverage_matrix")
        != expected_coverage_matrix
    ):
        raise ValueError(
            "generate report coverage matrix does not match the standard input"
        )
    if name != "browser":
        return
    viewports = payload.get("viewports")
    if (
        not isinstance(viewports, list)
        or len(viewports) != len(DEFAULT_VIEWPORTS)
        or not all(isinstance(item, dict) for item in viewports)
    ):
        raise ValueError("browser report must contain all canonical viewports")
    actual_viewports = tuple(
        (item.get("width"), item.get("height"))
        for item in viewports
    )
    if actual_viewports != expected_viewports:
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
        viewport_label = f"{viewport['width']}x{viewport['height']}"
        assert isinstance(slides, list)
        for slide in slides:
            measurements = slide.get("state_measurements")
            if (
                not isinstance(measurements, list)
                or len(measurements) != len(GEOMETRY_AUDIT_STATES)
                or [
                    measurement.get("state")
                    for measurement in measurements
                    if isinstance(measurement, Mapping)
                ]
                != list(GEOMETRY_AUDIT_STATES)
            ):
                raise ValueError(
                    "browser report must contain every geometry state"
                )
            for measurement in measurements:
                if (
                    not isinstance(measurement, Mapping)
                    or set(measurement) != STATE_MEASUREMENT_FIELDS
                    or measurement.get("viewport") != viewport_label
                    or any(
                        not isinstance(measurement.get(field), bool)
                        for field in (
                            "overflow",
                            "overlap",
                            "safe_area_violation",
                            "framed_in_viewport",
                            "visible",
                        )
                    )
                    or not isinstance(measurement.get("text_length"), int)
                    or isinstance(measurement.get("text_length"), bool)
                    or not isinstance(measurement.get("collisions"), list)
                ):
                    raise ValueError(
                        "browser report geometry state is invalid"
                    )
                if (
                    measurement["overflow"]
                    or measurement["overlap"]
                    or measurement["safe_area_violation"]
                    or not measurement["framed_in_viewport"]
                    or not measurement["visible"]
                    or measurement["text_length"] <= 0
                    or measurement["collisions"]
                ):
                    raise ValueError(
                        "browser report geometry state is unsafe"
                    )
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
    media_source_root: str | Path | None = None,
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
    scenario, deck_id = _artifact_identity(artifact_source)
    if scenario not in SUPPORTED_SCENARIOS:
        raise ValueError(f"artifact scenario is unsupported: {scenario}")
    expected_coverage_matrix: dict[str, Any] | None = None
    standard_registry: dict[str, dict[str, str]] | None = None
    standard_media_sources: tuple[_MediaSourceEvidence, ...] = ()
    if scenario == "standard":
        raw_standard_input = load_structured(input_source)
        if not isinstance(raw_standard_input, Mapping):
            raise ValueError("standard delivery input root must be an object")
        standard_media_sources = _resolved_media_sources(
            raw_standard_input,
            source_root=(
                Path(media_source_root).expanduser()
                if media_source_root is not None
                else input_source.parent
            ),
        )
        expected_coverage_matrix, standard_registry, standard_deck_id = (
            _standard_delivery_contract(
                input_source,
                artifact_source,
                media_sources=standard_media_sources,
            )
        )
        if standard_deck_id != deck_id:
            raise ValueError(
                "standard input deck_id does not match artifact"
            )
        if set(source_paths) != set(standard_registry):
            raise ValueError(
                "standard delivery sources must exactly match source_registry ids"
            )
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
            expected_coverage_matrix=expected_coverage_matrix,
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
    html = staged_artifact.read_text(encoding="utf-8")
    source_report = _validate_structured_artifact(
        artifact_source.read_text(encoding="utf-8"),
        artifact_source.parent,
    ).merge(validate_media_package(artifact_source, html))
    if not source_report.ok:
        raise ValueError(
            "artifact package is invalid: "
            f"{_media_failure_message(source_report)}"
        )
    media_entries: list[dict[str, Any]] = []
    media_reference = _artifact_media_reference(artifact_source)
    if media_reference is not None:
        sidecar_name, bundle_id = media_reference
        source_bundle = artifact_source.parent / sidecar_name / bundle_id
        staged_bundle = root / sidecar_name / bundle_id
        copied_media = _copy_regular_tree(
            source_bundle,
            staged_bundle,
            "artifact media bundle",
        )
        copied_report = validate_media_package(staged_artifact, html)
        if not copied_report.ok:
            raise ValueError(
                "copied media package is invalid: "
                f"{_media_failure_message(copied_report)}"
            )
        media_entries = [
            _entry(
                media_path,
                (
                    Path("../..")
                    / media_path.relative_to(root)
                ).as_posix(),
                run_id=run_id,
                artifact_sha256=artifact_sha256,
                role=(
                    "media-manifest"
                    if media_path.name == "media-manifest.json"
                    else "media"
                ),
                bundle_id=bundle_id,
            )
            for media_path in copied_media
        ]
    copied_contract = _validate_structured_artifact(
        staged_artifact.read_text(encoding="utf-8"),
        root,
    )
    if not copied_contract.ok:
        raise ValueError(
            "copied artifact package is invalid: "
            f"{_media_failure_message(copied_contract)}"
        )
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
    media_source_entries: list[dict[str, Any]] = []
    for index, item in enumerate(standard_media_sources, start=1):
        staged_media_source = (
            evidence_root
            / "media-sources"
            / f"{index:03d}"
            / item.source_name
        )
        _copy_file(item.path, staged_media_source)
        media_source_entries.append(
            _entry(
                staged_media_source,
                staged_media_source.relative_to(
                    evidence_root
                ).as_posix(),
                run_id=run_id,
                artifact_sha256=artifact_sha256,
                role="media-source",
                field_pointer=item.field_pointer,
                media_role=item.media_role,
                source_name=item.source_name,
                declared_value_sha256=item.declared_value_sha256,
            )
        )

    source_entries: list[dict[str, Any]] = []
    for raw_source_id, raw_source_path in source_paths.items():
        source_id = _safe_name(raw_source_id, "source id")
        source = _require_regular_file(raw_source_path, f"source {source_id}")
        declared_file_name = source.name
        if standard_registry is not None:
            declared_source = standard_registry[source_id]
            if _sha256(source) != declared_source["sha256"]:
                raise ValueError(
                    f"standard delivery source hash mismatch: {source_id}"
                )
            declared_file_name = declared_source["file_name"]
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
                file_name=declared_file_name,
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

    manifest = {
        "schema_version": DELIVERY_SCHEMA_VERSION,
        "run_id": run_id,
        "artifact_sha256": artifact_sha256,
        "scenario": scenario,
        "deck_id": deck_id,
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
        "media": media_entries,
        "media_sources": media_source_entries,
    }
    manifest_path = evidence_root / MANIFEST_NAME
    write_json_atomic(manifest_path, manifest)
    staged_report = _verify_manifest(manifest_path, staged_artifact)
    if not staged_report.ok:
        raise ValueError(
            "staged delivery bundle is invalid: "
            + _media_failure_message(staged_report)
        )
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
    media = payload.get("media", [])
    if isinstance(media, list):
        entries.extend(("media", entry) for entry in media)
    else:
        entries.append(("media", media))
    media_sources = payload.get("media_sources", [])
    if isinstance(media_sources, list):
        entries.extend(
            ("media_source", entry) for entry in media_sources
        )
    else:
        entries.append(("media_source", media_sources))
    return entries


def _entry_schema_error(role: str, entry: Mapping[str, Any]) -> str | None:
    kind = "report" if role.startswith("report:") else role
    expected_fields = ENTRY_FIELDS.get(kind)
    if expected_fields is None or set(entry) != expected_fields:
        return (
            f"{role} entry fields do not match schema version "
            f"{DELIVERY_SCHEMA_VERSION}"
        )
    raw_sha256 = entry.get("sha256")
    if (
        not isinstance(raw_sha256, str)
        or len(raw_sha256) != 64
        or any(character not in "0123456789abcdef" for character in raw_sha256)
    ):
        return f"{role} entry hash is invalid"
    if type(entry.get("bytes")) is not int or entry["bytes"] <= 0:
        return f"{role} entry byte count is invalid"

    expected_role = kind
    if kind == "media":
        raw_path = entry.get("path")
        expected_role = (
            "media-manifest"
            if isinstance(raw_path, str)
            and PurePosixPath(raw_path).name == "media-manifest.json"
            else "media"
        )
    elif kind == "media_source":
        expected_role = "media-source"
    if entry.get("role") != expected_role:
        return f"{role} entry role metadata is invalid"

    if kind == "report":
        report_name = role.partition(":")[2]
        if entry.get("report") != report_name:
            return f"{role} entry report metadata is invalid"
    elif kind == "source":
        source_id = entry.get("source_id")
        try:
            _safe_name(source_id, "source id")
        except ValueError:
            return f"{role} entry source_id metadata is invalid"
        try:
            require_safe_relative_source_file_name(entry.get("file_name"))
        except ValueError:
            return f"{role} entry file_name metadata is invalid"
        raw_path = entry.get("path")
        pure_path = (
            PurePosixPath(raw_path)
            if isinstance(raw_path, str) and raw_path
            else None
        )
        if (
            pure_path is None
            or pure_path.parent != PurePosixPath("sources")
            or Path(pure_path.name).stem != source_id
        ):
            return f"{role} entry source_id does not match its path"
    elif kind == "media":
        try:
            _safe_name(entry.get("bundle_id"), "media bundle id")
        except ValueError:
            return f"{role} entry bundle_id metadata is invalid"
    elif kind == "media_source":
        field_pointer = entry.get("field_pointer")
        if (
            not isinstance(field_pointer, str)
            or not field_pointer.startswith("/")
            or re.search(r"~(?![01])", field_pointer)
        ):
            return f"{role} entry field_pointer metadata is invalid"
        if entry.get("media_role") not in {
            "image",
            "video",
            "poster",
            "captions",
        }:
            return f"{role} entry media_role metadata is invalid"
        source_name = entry.get("source_name")
        if (
            not isinstance(source_name, str)
            or not source_name
            or source_name != PurePosixPath(
                source_name.replace("\\", "/")
            ).name
        ):
            return f"{role} entry source_name metadata is invalid"
        raw_path = entry.get("path")
        pure_path = (
            PurePosixPath(raw_path)
            if isinstance(raw_path, str) and raw_path
            else None
        )
        if (
            pure_path is None
            or len(pure_path.parts) != 3
            or pure_path.parts[0] != "media-sources"
            or not re.fullmatch(r"\d{3}", pure_path.parts[1])
            or pure_path.name != source_name
        ):
            return f"{role} entry path metadata is invalid"
        declared_digest = entry.get("declared_value_sha256")
        if (
            not isinstance(declared_digest, str)
            or len(declared_digest) != 64
            or any(
                character not in "0123456789abcdef"
                for character in declared_digest
            )
        ):
            return (
                f"{role} entry declared_value_sha256 metadata is invalid"
            )
    return None


def _provenance_entry(raw_entry: Any) -> Any:
    if not isinstance(raw_entry, Mapping):
        return raw_entry
    return {
        key: value
        for key, value in raw_entry.items()
        if key not in {"run_id", "artifact_sha256"}
    }


def _sorted_provenance_entries(raw_entries: Any) -> Any:
    return (
        sorted(
            (_provenance_entry(entry) for entry in raw_entries),
            key=lambda entry: json.dumps(
                entry,
                ensure_ascii=False,
                sort_keys=True,
            ),
        )
        if isinstance(raw_entries, list)
        else raw_entries
    )


def _report_provenance(
    manifest_root: Path,
    raw_entry: Any,
) -> Any:
    if not isinstance(raw_entry, Mapping):
        return raw_entry
    raw_path = raw_entry.get("path")
    if not isinstance(raw_path, str):
        return raw_entry
    report = _load_json_object(
        manifest_root / raw_path,
        "delivery provenance report",
    )
    normalized = json.loads(json.dumps(report, ensure_ascii=False))
    origin = normalized.get("origin")
    if isinstance(origin, str):
        split_origin = urlsplit(origin)
        if (
            split_origin.scheme == "file"
            and not split_origin.netloc
            and not split_origin.query
            and not split_origin.fragment
        ):
            normalized["origin"] = {
                "scheme": "file",
                "artifact": PurePosixPath(split_origin.path).name,
            }

    def normalize_absolute_path(value: Any) -> Any:
        if not isinstance(value, str):
            return value
        portable = value.replace("\\", "/")
        if (
            portable.startswith("/")
            or portable.startswith("//")
            or re.match(r"^[A-Za-z]:/", portable)
        ):
            return PurePosixPath(portable).name
        return value

    screenshots = normalized.get("screenshots")
    if isinstance(screenshots, list):
        normalized["screenshots"] = [
            normalize_absolute_path(item)
            for item in screenshots
        ]
    evidence = normalized.get("evidence")
    if isinstance(evidence, dict):
        evidence.pop("run_id", None)
        artifact_path = evidence.get("artifact_path")
        if isinstance(artifact_path, str):
            evidence["artifact_path"] = normalize_absolute_path(
                artifact_path
            )
    return {
        "path": raw_entry.get("path"),
        "role": raw_entry.get("role"),
        "report": raw_entry.get("report"),
        "payload": normalized,
    }


def _manifest_provenance(
    payload: Mapping[str, Any],
    manifest_root: Path,
) -> dict[str, Any]:
    raw_reports = payload.get("reports")
    normalized_reports = (
        {
            name: _report_provenance(manifest_root, entry)
            for name, entry in sorted(raw_reports.items())
        }
        if isinstance(raw_reports, Mapping)
        else raw_reports
    )
    return {
        "schema_version": payload.get("schema_version"),
        "artifact_sha256": payload.get("artifact_sha256"),
        "scenario": payload.get("scenario"),
        "deck_id": payload.get("deck_id"),
        "input": _provenance_entry(payload.get("input")),
        "sources": _sorted_provenance_entries(payload.get("sources")),
        "reports": normalized_reports,
        "screenshots": _sorted_provenance_entries(
            payload.get("screenshots")
        ),
        "media": _sorted_provenance_entries(payload.get("media")),
        "media_sources": _sorted_provenance_entries(
            payload.get("media_sources")
        ),
    }


def _evidence_tree_report(
    manifest_path: Path,
    payload: dict[str, Any],
) -> ValidationReport:
    root = manifest_path.parent
    expected = {MANIFEST_NAME}
    declared_paths: list[str] = []
    report = ValidationReport()
    for role, raw_entry in _entries(payload):
        if role in {"artifact", "media"} or not isinstance(raw_entry, dict):
            continue
        raw_path = raw_entry.get("path")
        pure_path = (
            PurePosixPath(raw_path)
            if isinstance(raw_path, str) and raw_path
            else None
        )
        if (
            pure_path is None
            or pure_path.is_absolute()
            or any(part in {"", ".", ".."} for part in pure_path.parts)
        ):
            report = report.merge(
                _issue(
                    "delivery_path_invalid",
                    f"{role} path is not a safe evidence-relative path",
                )
            )
            continue
        declared_path = pure_path.as_posix()
        declared_paths.append(declared_path)
        expected.add(declared_path)

    if len(declared_paths) != len(set(declared_paths)):
        report = report.merge(
            _issue(
                "delivery_manifest_invalid",
                "delivery manifest contains duplicate evidence paths",
            )
        )

    actual: set[str] = set()
    if root.is_symlink() or not root.is_dir():
        return report.merge(
            _issue(
                "delivery_path_invalid",
                "evidence root must be a normal directory",
            )
        )
    for current_root, directories, files in os.walk(root, followlinks=False):
        current = Path(current_root)
        for name in tuple(directories):
            directory = current / name
            if directory.is_symlink():
                report = report.merge(
                    _issue(
                        "delivery_path_invalid",
                        f"evidence contains a directory symlink: {name}",
                    )
                )
                directories.remove(name)
        for name in files:
            candidate = current / name
            relative = candidate.relative_to(root).as_posix()
            if candidate.is_symlink() or not candidate.is_file():
                report = report.merge(
                    _issue(
                        "delivery_path_invalid",
                        f"evidence contains a non-regular file: {relative}",
                    )
                )
            else:
                actual.add(relative)
    if actual != expected:
        report = report.merge(
            _issue(
                "delivery_manifest_invalid",
                "evidence files do not exactly match the delivery manifest",
            )
        )
    return report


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
    if role == "media":
        expected_output = expected_artifact_path.resolve(strict=False)
        expected_sidecar = (
            expected_output.parent / f"{expected_output.stem}.assets"
        )
        pure_path = PurePosixPath(raw_path)
        if (
            len(pure_path.parts) < 5
            or pure_path.parts[:2] != ("..", "..")
            or pure_path.parts[2] != expected_sidecar.name
            or any(part in {"", ".", ".."} for part in pure_path.parts[2:])
        ):
            return None, _issue(
                "delivery_path_invalid",
                "media path must use ../../<deck>.assets/<bundle>/<file>",
            )
        try:
            relative = candidate.relative_to(expected_sidecar)
        except ValueError:
            return None, _issue(
                "delivery_path_invalid",
                "media path leaves the delivered media sidecar",
            )
        if not relative.parts:
            return None, _issue(
                "delivery_path_invalid",
                "media path must name a file inside the delivered media sidecar",
            )
        actual_sidecar = (
            artifact_path.parent / f"{artifact_path.stem}.assets"
        )
        actual = (actual_sidecar / relative).resolve(strict=False)
        try:
            actual.relative_to(actual_sidecar.resolve(strict=False))
        except ValueError:
            return None, _issue(
                "delivery_path_invalid",
                "media path leaves the staged media sidecar",
            )
        return actual, ValidationReport()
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

    if set(payload) != MANIFEST_FIELDS:
        return _issue(
            "delivery_manifest_invalid",
            (
                "manifest fields do not match schema version "
                f"{DELIVERY_SCHEMA_VERSION}"
            ),
        )
    if type(payload.get("schema_version")) is not int or (
        payload["schema_version"] != DELIVERY_SCHEMA_VERSION
    ):
        return _issue(
            "delivery_manifest_invalid",
            (
                "manifest schema_version must be "
                f"{DELIVERY_SCHEMA_VERSION}"
            ),
        )
    run_id = payload.get("run_id")
    artifact_sha256 = payload.get("artifact_sha256")
    scenario = payload.get("scenario")
    deck_id = payload.get("deck_id")
    if not isinstance(run_id, str) or not run_id:
        return _issue("delivery_manifest_invalid", "manifest run_id is missing")
    if not isinstance(scenario, str) or scenario not in SUPPORTED_SCENARIOS:
        return _issue("delivery_manifest_invalid", "manifest scenario is invalid")
    if not isinstance(deck_id, str) or not deck_id.strip():
        return _issue("delivery_manifest_invalid", "manifest deck_id is invalid")
    if not isinstance(payload.get("generated_at"), str) or not payload[
        "generated_at"
    ]:
        return _issue(
            "delivery_manifest_invalid",
            "manifest generated_at is invalid",
        )
    canonical_viewports = [
        {"width": width, "height": height} for width, height in DEFAULT_VIEWPORTS
    ]
    if payload.get("viewports") != canonical_viewports:
        return _issue(
            "delivery_manifest_invalid",
            "manifest viewports must exactly match the canonical viewports",
        )
    manifest_viewports = tuple(
        (viewport["width"], viewport["height"])
        for viewport in canonical_viewports
    )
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
    media_entries = payload.get("media", [])
    if not isinstance(media_entries, list):
        return _issue("delivery_manifest_invalid", "manifest media must be an array")
    media_source_entries = payload.get("media_sources", [])
    if not isinstance(media_source_entries, list):
        return _issue(
            "delivery_manifest_invalid",
            "manifest media_sources must be an array",
        )

    try:
        expected_slide_ids = _artifact_slide_ids(artifact_path)
        report = ValidationReport()
    except ValueError as exc:
        expected_slide_ids = ()
        report = _issue("delivery_artifact_invalid", str(exc))
    try:
        artifact_scenario, artifact_deck_id = _artifact_identity(artifact_path)
        if artifact_scenario != scenario or artifact_deck_id != deck_id:
            report = report.merge(
                _issue(
                    "delivery_binding_mismatch",
                    "manifest scenario and deck_id do not match the delivered HTML",
                )
            )
    except ValueError as exc:
        report = report.merge(_issue("delivery_artifact_invalid", str(exc)))
    source_ids = [
        entry.get("source_id")
        for entry in payload["sources"]
        if isinstance(entry, Mapping)
    ]
    if (
        len(source_ids) == len(payload["sources"])
        and all(isinstance(source_id, str) for source_id in source_ids)
        and len(set(source_ids)) != len(source_ids)
    ):
        report = report.merge(
            _issue(
                "delivery_manifest_invalid",
                "manifest source ids must be unique",
            )
        )
    media_source_pointers = [
        entry.get("field_pointer")
        for entry in media_source_entries
        if isinstance(entry, Mapping)
    ]
    if (
        len(media_source_pointers) == len(media_source_entries)
        and all(
            isinstance(pointer, str)
            for pointer in media_source_pointers
        )
        and len(set(media_source_pointers))
        != len(media_source_pointers)
    ):
        report = report.merge(
            _issue(
                "delivery_manifest_invalid",
                "manifest media source pointers must be unique",
            )
        )
    report = report.merge(_evidence_tree_report(manifest_path, payload))
    try:
        media_reference = _artifact_media_reference(artifact_path)
    except ValueError as exc:
        media_reference = None
        report = report.merge(_issue("delivery_artifact_invalid", str(exc)))
    if media_reference is None:
        if media_entries:
            report = report.merge(
                _issue(
                    "delivery_manifest_invalid",
                    "manifest lists media for an artifact without a media package",
                )
            )
    else:
        sidecar_name, bundle_id = media_reference
        bundle_root = artifact_path.parent / sidecar_name / bundle_id
        actual_media_paths = {
            (
                Path("../..")
                / sidecar_name
                / bundle_id
                / candidate.relative_to(bundle_root)
            ).as_posix()
            for candidate in bundle_root.rglob("*")
            if candidate.is_file() and not candidate.is_symlink()
        } if bundle_root.is_dir() and not bundle_root.is_symlink() else set()
        declared_media_path_list = [
            entry.get("path")
            for entry in media_entries
            if isinstance(entry, dict) and isinstance(entry.get("path"), str)
        ]
        declared_media_paths = set(declared_media_path_list)
        media_entries_valid = (
            len(declared_media_path_list) == len(media_entries)
            and len(declared_media_paths) == len(declared_media_path_list)
            and all(
                entry.get("bundle_id") == bundle_id
                for entry in media_entries
                if isinstance(entry, dict)
            )
        )
        if (
            not media_entries_valid
            or declared_media_paths != actual_media_paths
        ):
            report = report.merge(
                _issue(
                    "delivery_manifest_invalid",
                    "manifest media entries do not match the artifact media bundle",
                )
            )
    try:
        html = artifact_path.read_text(encoding="utf-8")
        report = report.merge(
            _validate_structured_artifact(
                html,
                artifact_path.parent,
            )
        ).merge(validate_media_package(artifact_path, html))
    except (OSError, UnicodeDecodeError) as exc:
        report = report.merge(
            _issue("delivery_artifact_invalid", f"cannot read artifact media: {exc}")
        )
    resolved_entries: dict[str, list[tuple[dict[str, Any], Path]]] = {}
    loaded_report_payloads: dict[str, dict[str, Any]] = {}
    for role, raw_entry in _entries(payload):
        if not isinstance(raw_entry, dict):
            report = report.merge(
                _issue("delivery_manifest_invalid", f"{role} entry is invalid")
            )
            continue
        schema_error = _entry_schema_error(role, raw_entry)
        if schema_error is not None:
            report = report.merge(
                _issue("delivery_manifest_invalid", schema_error)
            )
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
        resolved_entries.setdefault(role, []).append((raw_entry, candidate))
        if role.startswith("report:"):
            name = role.partition(":")[2]
            try:
                loaded_report_payloads[name] = _load_json_object(
                    candidate,
                    f"{name} report",
                )
            except ValueError as exc:
                report = report.merge(
                    _issue("delivery_report_invalid", str(exc))
                )

    expected_coverage_matrix: dict[str, Any] | None = None
    if scenario == "standard":
        resolved_inputs = resolved_entries.get("input", [])
        if len(resolved_inputs) == 1:
            try:
                resolved_media_sources = tuple(
                    _MediaSourceEvidence(
                        str(entry.get("field_pointer", "")),
                        str(entry.get("media_role", "")),
                        str(entry.get("source_name", "")),
                        str(entry.get("declared_value_sha256", "")),
                        path,
                    )
                    for entry, path in resolved_entries.get(
                        "media_source",
                        [],
                    )
                )
                (
                    expected_coverage_matrix,
                    standard_registry,
                    standard_deck_id,
                ) = (
                    _standard_delivery_contract(
                        resolved_inputs[0][1],
                        artifact_path,
                        media_sources=resolved_media_sources,
                    )
                )
            except ValueError as exc:
                standard_registry = None
                message = str(exc)
                if (
                    "artifact content" in message
                    or "deck_id does not match artifact" in message
                ):
                    code = "delivery_binding_mismatch"
                elif "media source" in message:
                    code = "delivery_manifest_invalid"
                else:
                    code = "delivery_report_invalid"
                report = report.merge(_issue(code, message))
            if standard_registry is not None:
                if standard_deck_id != deck_id:
                    report = report.merge(
                        _issue(
                            "delivery_binding_mismatch",
                            (
                                "standard input deck_id does not match "
                                "the delivered artifact"
                            ),
                        )
                    )
                raw_source_entries = [
                    entry
                    for entry in payload["sources"]
                    if isinstance(entry, dict)
                ]
                sources_by_id = {
                    entry.get("source_id"): entry
                    for entry in raw_source_entries
                    if isinstance(entry.get("source_id"), str)
                }
                if (
                    len(raw_source_entries) != len(payload["sources"])
                    or len(sources_by_id) != len(raw_source_entries)
                    or set(sources_by_id) != set(standard_registry)
                    or any(
                        entry.get("file_name")
                        != standard_registry[source_id]["file_name"]
                        or entry.get("sha256")
                        != standard_registry[source_id]["sha256"]
                        for source_id, entry in sources_by_id.items()
                    )
                ):
                    report = report.merge(
                        _issue(
                            "delivery_manifest_invalid",
                            (
                                "manifest source metadata does not match "
                                "the standard input registry"
                            ),
                        )
                    )

    browser_payload = loaded_report_payloads.get("browser")
    if isinstance(browser_payload, dict):
        raw_report_screenshots = browser_payload.get("screenshots")
        report_screenshot_paths = (
            [
                (PurePosixPath("screenshots") / Path(path).name).as_posix()
                for path in raw_report_screenshots
            ]
            if isinstance(raw_report_screenshots, list)
            and all(isinstance(path, str) for path in raw_report_screenshots)
            else []
        )
        manifest_screenshot_paths = [
            entry.get("path")
            for entry in payload["screenshots"]
            if isinstance(entry, Mapping)
        ]
        if (
            len(report_screenshot_paths) != len(manifest_screenshot_paths)
            or set(report_screenshot_paths)
            != set(manifest_screenshot_paths)
        ):
            report = report.merge(
                _issue(
                    "delivery_binding_mismatch",
                    (
                        "manifest screenshots do not exactly match "
                        "the browser report"
                    ),
                )
            )

    for name, report_payload in loaded_report_payloads.items():
        try:
            _validate_report_payload(
                report_payload,
                name=name,
                run_id=run_id,
                artifact_sha256=artifact_sha256,
                expected_slide_ids=expected_slide_ids,
                expected_viewports=manifest_viewports,
                expected_coverage_matrix=expected_coverage_matrix,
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
            evidence_sidecar = output.parent / f"{output.stem}.evidence"
            if evidence_sidecar.is_symlink() or (
                evidence_sidecar.exists() and not evidence_sidecar.is_dir()
            ):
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

            evidence_sidecar.mkdir(parents=True, exist_ok=True)
            final_evidence = evidence_sidecar / bundle.artifact_sha256
            evidence_installed = False
            evidence_temporary = Path(
                tempfile.mkdtemp(
                    prefix=f".{bundle.artifact_sha256}.",
                    dir=evidence_sidecar,
                )
            )
            media_sidecar: Path | None = None
            media_bundle_target: Path | None = None
            media_temporary_root: Path | None = None
            media_installed = False
            html_temporary: Path | None = None
            backup: Path | None = None
            html_committed = False
            retain_backup = False
            retain_installed_dependencies = False
            try:
                _copy_regular_tree(
                    bundle.manifest_path.parent,
                    evidence_temporary,
                    "staged delivery evidence",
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
                    existing_payload = _load_json_object(
                        final_evidence / MANIFEST_NAME,
                        "existing delivery manifest",
                    )
                    if _manifest_provenance(
                        existing_payload,
                        final_evidence,
                    ) != _manifest_provenance(
                        payload,
                        evidence_temporary,
                    ):
                        return _failure(
                            "delivery_provenance_mismatch",
                            (
                                "existing evidence provenance does not match "
                                "the staged bundle"
                            ),
                        )
                else:
                    os.replace(evidence_temporary, final_evidence)
                    evidence_installed = True
                    _fsync_directory(evidence_sidecar)

                media_reference = _artifact_media_reference(bundle.artifact_path)
                if media_reference is not None:
                    sidecar_name, bundle_id = media_reference
                    media_sidecar = output.parent / sidecar_name
                    if media_sidecar.is_symlink() or (
                        media_sidecar.exists() and not media_sidecar.is_dir()
                    ):
                        return _failure(
                            "delivery_path_invalid",
                            "media target must be a normal directory",
                        )
                    media_sidecar.mkdir(parents=True, exist_ok=True)
                    staged_media_bundle = (
                        bundle.artifact_path.parent / sidecar_name / bundle_id
                    )
                    media_bundle_target = media_sidecar / bundle_id
                    if (
                        media_bundle_target.exists()
                        or media_bundle_target.is_symlink()
                    ):
                        if (
                            media_bundle_target.is_symlink()
                            or not media_bundle_target.is_dir()
                        ):
                            return _failure(
                                "media_bundle_collision",
                                "content-addressed media target is unsafe",
                            )
                    else:
                        media_temporary_root = Path(
                            tempfile.mkdtemp(
                                prefix=f".{bundle_id}.",
                                dir=media_sidecar,
                            )
                        )
                        temporary_bundle = media_temporary_root / bundle_id
                        _copy_regular_tree(
                            staged_media_bundle,
                            temporary_bundle,
                            "staged media bundle",
                        )
                        os.replace(temporary_bundle, media_bundle_target)
                        media_installed = True
                        _fsync_directory(media_sidecar)
                    candidate_html = bundle.artifact_path.read_text(
                        encoding="utf-8"
                    )
                    installed_media_report = validate_media_package(
                        output,
                        candidate_html,
                    ).merge(
                        _validate_structured_artifact(
                            candidate_html,
                            output.parent,
                        )
                    )
                    if not installed_media_report.ok:
                        return DeliveryResult(installed_media_report)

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
                reopened_html = output.read_text(encoding="utf-8")
                reopened_report = _validate_structured_artifact(
                    reopened_html,
                    output.parent,
                )
                installed_result = (
                    verify_delivery_bundle(output)
                    if reopened_report.ok
                    else DeliveryResult(reopened_report)
                )
                if not installed_result.ok:
                    if backup is not None:
                        os.replace(backup, output)
                        backup = None
                    else:
                        output.unlink(missing_ok=True)
                    html_committed = False
                    try:
                        _fsync_directory(output.parent)
                    except OSError:
                        retain_installed_dependencies = True
                        raise
                    if evidence_installed and not retain_installed_dependencies:
                        shutil.rmtree(final_evidence, ignore_errors=True)
                    if (
                        media_installed
                        and media_bundle_target is not None
                        and not retain_installed_dependencies
                    ):
                        shutil.rmtree(media_bundle_target, ignore_errors=True)
                    return installed_result
                return DeliveryResult(
                    installed_result.report,
                    output,
                    final_manifest,
                    installed_result.run_id,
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
                        retain_installed_dependencies = True
                if (
                    not html_committed
                    and evidence_installed
                    and not retain_installed_dependencies
                ):
                    shutil.rmtree(final_evidence, ignore_errors=True)
                if (
                    not html_committed
                    and media_installed
                    and media_bundle_target is not None
                    and not retain_installed_dependencies
                ):
                    shutil.rmtree(media_bundle_target, ignore_errors=True)
                raise
            finally:
                if html_temporary is not None:
                    html_temporary.unlink(missing_ok=True)
                if backup is not None and not retain_backup:
                    backup.unlink(missing_ok=True)
                if evidence_temporary.exists():
                    shutil.rmtree(evidence_temporary, ignore_errors=True)
                if (
                    media_temporary_root is not None
                    and media_temporary_root.exists()
                ):
                    shutil.rmtree(media_temporary_root, ignore_errors=True)
                if (
                    not html_committed
                    and evidence_installed
                    and not retain_installed_dependencies
                    and final_evidence.exists()
                ):
                    shutil.rmtree(final_evidence, ignore_errors=True)
                if (
                    not html_committed
                    and media_installed
                    and media_bundle_target is not None
                    and not retain_installed_dependencies
                    and media_bundle_target.exists()
                ):
                    shutil.rmtree(media_bundle_target, ignore_errors=True)
                try:
                    evidence_sidecar.rmdir()
                except OSError:
                    pass
                if media_sidecar is not None:
                    try:
                        media_sidecar.rmdir()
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
    try:
        run_id = str(_load_json_object(manifest_path, "delivery manifest")["run_id"])
    except (ValueError, KeyError):
        run_id = ""
    return DeliveryResult(
        report,
        output if report.ok else None,
        manifest_path,
        run_id,
    )
