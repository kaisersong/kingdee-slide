from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any
from urllib.parse import quote

from bs4 import BeautifulSoup

from kingdee_slide.brand.contract import resolve_brand
from kingdee_slide.errors import (
    ContractError,
    InputSchemaError,
    KingdeeSlideError,
    ScenarioNotFoundError,
)
from kingdee_slide.io import load_structured, write_json_atomic
from kingdee_slide.ir import Component, KingdeeDeck, Slide
from kingdee_slide.media import (
    BUNDLE_RE,
    MediaBundlePlan,
    media_evidence,
    prepare_media_input,
    validate_media_package,
)
from kingdee_slide.provenance import artifact_evidence
from kingdee_slide.registry import ScenarioRegistry
from kingdee_slide.renderer.html import render_deck
from kingdee_slide.scenarios.meeting_report import MEETING_REPORT_SCENARIO
from kingdee_slide.scenarios.standard import STANDARD_SCENARIO
from kingdee_slide.validation.brand import validate_brand_html
from kingdee_slide.validation.html import validate_html_text
from kingdee_slide.validation.ir import validate_deck_or_raise
from kingdee_slide.validation.issues import Issue, ValidationReport


BrowserRunner = Callable[[Path], Any]
STRICT_ESCALATION_CODES = {
    "meeting_source_trace_missing",
    "meeting_source_trace_uncovered",
    "source_trace_missing",
    "source_missing",
    "source_unverified",
    "manifest_mismatch",
    "unsupported_scenario",
    "unsupported_policy_version",
}
SUPPORTED_SCENARIOS = frozenset({"standard", "meeting-report"})
SUPPORTED_POLICY_VERSION = "1"
GEOMETRY_RETRY_CODES = frozenset(
    {
        "occupancy_underuse",
        "browser_overflow",
        "content_element_overlap",
        "empty_grid_slot",
        "metric_value_wrap",
        "text_paint_overflow",
    }
)
SINGLE_COMPONENT_RETRY_CODES = frozenset(
    {"browser_overflow", "metric_value_wrap", "text_paint_overflow"}
)
MAX_LAYOUT_RETRY_ROUNDS = 3
GLOBAL_RETRY_TARGET = "*"


@dataclass(frozen=True)
class PipelineResult:
    report: ValidationReport
    output_path: Path | None = None
    deck: KingdeeDeck | None = None

    @property
    def ok(self) -> bool:
        return self.report.ok


def _registry() -> ScenarioRegistry:
    root = Path(__file__).resolve().parent
    registry = ScenarioRegistry()
    registry.register_from_manifest(
        STANDARD_SCENARIO,
        root / "scenarios/standard/manifest.json",
    )
    registry.register_from_manifest(
        MEETING_REPORT_SCENARIO,
        root / "scenarios/meeting_report/manifest.json",
    )
    return registry


def unavailable_browser_runner(_: Path) -> ValidationReport:
    return ValidationReport(
        (Issue("browser_unavailable", "Playwright browser QA is not available"),)
    )


def production_browser_runner(path: Path) -> Any:
    from kingdee_slide.validation.browser import run_browser_qa

    return run_browser_qa(path)


def _browser_report(path: Path, browser_runner: BrowserRunner) -> ValidationReport:
    try:
        result = browser_runner(path)
    except Exception as exc:  # Browser process failures are validation evidence.
        return ValidationReport(
            (Issue("browser_runner_error", f"browser QA failed: {exc}"),)
        )
    if isinstance(result, ValidationReport):
        return result
    for attribute in ("report", "validation_report"):
        candidate = getattr(result, attribute, None)
        if isinstance(candidate, ValidationReport):
            return candidate
    return ValidationReport(
        (Issue("browser_runner_contract", "browser runner returned an invalid report"),)
    )


def _artifact_metadata_report(html_text: str) -> ValidationReport:
    soup = BeautifulSoup(html_text, "html.parser")
    body = soup.body
    if body is None:
        return ValidationReport()
    issues: list[Issue] = []
    scenario = str(body.get("data-scenario", ""))
    if scenario not in SUPPORTED_SCENARIOS:
        issues.append(
            Issue(
                "unsupported_scenario",
                f"unsupported or missing scenario metadata: {scenario or '<missing>'}",
                "warning",
            )
        )
    policy_version = str(body.get("data-policy-version", ""))
    if policy_version != SUPPORTED_POLICY_VERSION:
        issues.append(
            Issue(
                "unsupported_policy_version",
                f"unsupported policy version: {policy_version or '<missing>'}",
                "warning",
            )
        )
    brand_contract = str(body.get("data-brand-contract", ""))
    try:
        resolve_brand(brand_contract)
    except ContractError:
        issues.append(
            Issue(
                "manifest_mismatch",
                f"brand contract mismatch: {brand_contract or '<missing>'}",
                "warning",
            )
        )
    trace_status = str(body.get("data-source-trace-status", ""))
    if scenario == "standard":
        trace_coverage = str(body.get("data-source-trace-coverage", ""))
        fact_assurance = str(body.get("data-source-fact-assurance", ""))
        if trace_coverage == "missing":
            issues.append(
                Issue("source_trace_missing", "artifact has no source trace", "warning")
            )
        elif trace_coverage != "complete":
            issues.append(
                Issue(
                    "source_unverified",
                    (
                        "artifact source trace coverage is "
                        f"{trace_coverage or '<missing>'}"
                    ),
                    "warning",
                )
            )
        if fact_assurance not in {
            "rendered-source",
            "primary-source-verified",
            "unverified",
        }:
            issues.append(
                Issue(
                    "source_unverified",
                    (
                        "artifact source fact assurance is "
                        f"{fact_assurance or '<missing>'}"
                    ),
                    "warning",
                )
            )
    elif trace_status == "missing":
        issues.append(
            Issue("source_trace_missing", "artifact has no source trace", "warning")
        )
    elif trace_status != "verified":
        issues.append(
            Issue(
                "source_unverified",
                f"artifact source trace status is {trace_status or '<missing>'}",
                "warning",
            )
        )
    return ValidationReport(tuple(issues))


def _scenario_preflight(scenario: Any, model: Any, deck: KingdeeDeck) -> ValidationReport:
    report = scenario.validate(model, deck)
    if not isinstance(report, ValidationReport):
        raise ContractError("scenario validate must return ValidationReport")
    return report


def _write_report(
    path: str | Path | None,
    report: ValidationReport,
    evidence: dict[str, Any] | None = None,
) -> ValidationReport:
    if path is None:
        return report
    try:
        payload = report.to_dict()
        if evidence is not None:
            payload["evidence"] = evidence
        write_json_atomic(path, payload)
    except OSError as exc:
        return report.merge(
            ValidationReport(
                (Issue("report_write_error", f"cannot write validation report: {exc}"),)
            )
        )
    return report


def _failure(
    report: ValidationReport,
    report_path: str | Path | None,
    deck: KingdeeDeck | None = None,
) -> PipelineResult:
    return PipelineResult(_write_report(report_path, report), None, deck)


def _paths_alias(left: str | Path, right: str | Path) -> bool:
    left_path = Path(left).expanduser()
    right_path = Path(right).expanduser()
    if left_path.resolve(strict=False) == right_path.resolve(strict=False):
        return True
    try:
        return left_path.exists() and right_path.exists() and os.path.samefile(left_path, right_path)
    except OSError:
        return False


def _path_contract_report(
    input_path: str | Path,
    output_path: str | Path,
    report_path: str | Path | None,
) -> ValidationReport:
    pairs: list[tuple[str, str | Path, str, str | Path]] = [
        ("input", input_path, "output", output_path)
    ]
    if report_path is not None:
        pairs.extend(
            [
                ("input", input_path, "report", report_path),
                ("output", output_path, "report", report_path),
            ]
        )
    for left_name, left, right_name, right in pairs:
        if _paths_alias(left, right):
            return ValidationReport(
                (
                    Issue(
                        "path_alias",
                        f"{left_name} and {right_name} paths must not alias",
                    ),
                )
            )
    return ValidationReport()


def _geometry_retry_targets(
    report: ValidationReport,
) -> dict[str, set[str]] | None:
    fatal_codes = {issue.code for issue in report.fatal}
    if not fatal_codes or not fatal_codes.issubset(GEOMETRY_RETRY_CODES):
        return None
    targets: dict[str, set[str]] = {}
    for issue in report.fatal:
        key = issue.slide_id or GLOBAL_RETRY_TARGET
        targets.setdefault(key, set()).add(issue.code)
    return targets


def _split_slide(slide: Slide) -> tuple[Slide, ...]:
    if slide.role != "content" or len(slide.components) < 2:
        return (slide,)
    return tuple(
        replace(
            slide,
            id=slide.id if index == 1 else f"{slide.id}-retry-{index:02d}",
            layout="wide",
            components=(component,),
        )
        for index, component in enumerate(slide.components, start=1)
    )


def _split_single_component_slide(slide: Slide) -> tuple[Slide, ...]:
    if slide.role != "content" or len(slide.components) != 1:
        return (slide,)
    component = slide.components[0]
    item_field = {
        "metrics": "items",
        "simple-table": "rows",
    }.get(component.kind)
    values = component.data.get(item_field) if item_field else None
    if not isinstance(values, list) or len(values) < 2:
        return (slide,)
    split_at = (len(values) + 1) // 2
    chunks = (values[:split_at], values[split_at:])
    return tuple(
        replace(
            slide,
            id=slide.id if index == 1 else f"{slide.id}-retry-{index:02d}",
            title=slide.title if index == 1 else f"{slide.title}（续）",
            layout="wide",
            components=(
                Component(
                    kind=component.kind,
                    data={**component.data, item_field: list(chunk)},
                    source_refs=component.source_refs,
                ),
            ),
        )
        for index, chunk in enumerate(chunks, start=1)
    )


def _retry_layout(
    deck: KingdeeDeck,
    targets: dict[str, set[str]],
    round_number: int,
) -> KingdeeDeck | None:
    global_codes = targets.get(GLOBAL_RETRY_TARGET, set())
    selected = {
        slide.id
        for slide in deck.slides
        if slide.role == "content"
        and (global_codes or slide.id in targets)
    }
    existing_ids = {slide.id for slide in deck.slides}
    changed = False
    slides: list[Slide] = []
    for slide in deck.slides:
        if slide.id not in selected or slide.role != "content":
            slides.append(slide)
            continue
        issue_codes = global_codes | targets.get(slide.id, set())
        if (
            len(slide.components) == 1
            and issue_codes.intersection(SINGLE_COMPONENT_RETRY_CODES)
            and "-retry-" not in slide.id
            and not any(
                existing_id.startswith(f"{slide.id}-retry-")
                for existing_id in existing_ids
            )
        ):
            split = _split_single_component_slide(slide)
            slides.extend(split)
            changed = changed or split != (slide,)
            continue
        if round_number == MAX_LAYOUT_RETRY_ROUNDS:
            split = _split_slide(slide)
            slides.extend(split)
            changed = changed or split != (slide,)
            continue
        layout = slide.layout or (
            "wide" if len(slide.components) <= 1 else "two-column"
        )
        if layout == "wide" and len(slide.components) > 1:
            slides.append(replace(slide, layout="two-column"))
            changed = True
        elif layout in {"two-column", "grid"}:
            slides.append(replace(slide, layout="stacked"))
            changed = True
        elif layout == "stacked":
            split = _split_slide(slide)
            slides.extend(split)
            changed = changed or split != (slide,)
        else:
            slides.append(slide)
    return replace(deck, slides=tuple(slides)) if changed else None


def _source_mapping_shape(deck: KingdeeDeck) -> tuple[object, ...]:
    return tuple(
        (
            slide.id,
            slide.role,
            slide.title,
            slide.subtitle,
            tuple(slide.source_refs),
            tuple(
                (component.kind, component.data, tuple(component.source_refs))
                for component in slide.components
            ),
        )
        for slide in deck.slides
    )


def _write_temporary_html(path: Path, html_text: str) -> None:
    with path.open("w", encoding="utf-8") as handle:
        handle.write(html_text)
        handle.flush()
        os.fsync(handle.fileno())


def _fsync_directory(path: Path) -> None:
    descriptor = os.open(path, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


@contextmanager
def _output_lock(output: Path):
    import fcntl

    lock_root = Path(tempfile.gettempdir()) / f"kingdee-slide-locks-{os.getuid()}"
    lock_root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if lock_root.is_symlink() or not lock_root.is_dir() or lock_root.stat().st_uid != os.getuid():
        raise OSError("media lock directory is unsafe")
    lock_key = hashlib.sha256(
        os.fsencode(str(output.expanduser().resolve(strict=False)))
    ).hexdigest()
    lock_path = lock_root / f"{lock_key}.lock"
    flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(lock_path, flags, 0o600)
    with os.fdopen(descriptor, "a+b") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _conservative_media_cleanup(
    output: Path,
    sidecar: Path,
    current_bundle_id: str | None,
) -> ValidationReport:
    if not sidecar.exists():
        return ValidationReport()
    if sidecar.is_symlink() or not sidecar.is_dir():
        return ValidationReport(
            (Issue("media_cleanup_skipped", "media sidecar is not a normal directory", "warning"),)
        )
    issues: list[Issue] = []
    for child in tuple(sidecar.iterdir()):
        if child.name == current_bundle_id:
            continue
        if not BUNDLE_RE.fullmatch(child.name) or child.is_symlink() or not child.is_dir():
            issues.append(
                Issue(
                    "media_cleanup_skipped",
                    f"unknown sidecar entry was preserved: {child.name}",
                    "warning",
                )
            )
            continue
        manifest = child / "media-manifest.json"
        try:
            payload = json.loads(manifest.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, ValueError):
            issues.append(
                Issue(
                    "media_cleanup_skipped",
                    f"unverified media bundle was preserved: {child.name}",
                    "warning",
                )
            )
            continue
        assets = payload.get("assets") if isinstance(payload, dict) else None
        if not isinstance(assets, list):
            assets = []
        sidecar_url = quote(sidecar.name, safe=".-_")
        references = "".join(
            f'<img src="./{sidecar_url}/{child.name}/{asset.get("path", "")}">'
            for asset in assets
            if isinstance(asset, dict)
        )
        synthetic_html = (
            f'<html><body data-media-manifest="./{sidecar_url}/{child.name}/media-manifest.json">'
            f"{references}</body></html>"
        )
        if payload.get("deck_file") != output.name or not validate_media_package(
            output, synthetic_html
        ).ok:
            issues.append(
                Issue(
                    "media_cleanup_skipped",
                    f"unverified media bundle was preserved: {child.name}",
                    "warning",
                )
            )
            continue
        shutil.rmtree(child)
    try:
        sidecar.rmdir()
    except OSError:
        pass
    return ValidationReport(tuple(issues))


def _publish_staged_package(
    output: Path,
    stage_html: Path,
    stage_root: Path,
    html_text: str,
    bundle: MediaBundlePlan | None,
) -> ValidationReport:
    backup: Path | None = None
    installed_bundle: Path | None = None
    installed_new = False
    sidecar = output.parent / f"{output.stem}.assets"
    try:
        if output.is_symlink() or (output.exists() and not output.is_file()):
            return ValidationReport(
                (Issue("output_not_regular", "output HTML must be a regular file"),)
            )
        if sidecar.is_symlink() or (sidecar.exists() and not sidecar.is_dir()):
            return ValidationReport(
                (Issue("media_sidecar_invalid", "target sidecar is not a normal directory"),)
            )
        if bundle is not None:
            sidecar.mkdir(parents=True, exist_ok=True)
            staged_bundle = stage_root / bundle.sidecar_name / bundle.bundle_id
            installed_bundle = sidecar / bundle.bundle_id
            if installed_bundle.exists() or installed_bundle.is_symlink():
                if installed_bundle.is_symlink() or not installed_bundle.is_dir():
                    return ValidationReport(
                        (Issue("media_bundle_collision", "media bundle target is unsafe"),)
                    )
                staged_manifest = (staged_bundle / "media-manifest.json").read_bytes()
                installed_manifest = (installed_bundle / "media-manifest.json").read_bytes()
                if staged_manifest != installed_manifest:
                    return ValidationReport(
                        (Issue("media_bundle_collision", "media bundle id collision"),)
                    )
            else:
                os.replace(staged_bundle, installed_bundle)
                installed_new = True
                _fsync_directory(sidecar)
            installed_report = validate_media_package(output, html_text)
            if not installed_report.ok:
                if installed_new and installed_bundle.exists():
                    shutil.rmtree(installed_bundle)
                return installed_report

        if output.exists():
            descriptor, backup_name = tempfile.mkstemp(
                prefix=f".{output.name}.", suffix=".backup", dir=output.parent
            )
            os.close(descriptor)
            backup = Path(backup_name)
            shutil.copy2(output, backup)
        os.replace(stage_html, output)
        _fsync_directory(output.parent)
        final_report = validate_media_package(output, html_text)
        if not final_report.ok:
            if backup is not None:
                os.replace(backup, output)
                backup = None
            else:
                output.unlink(missing_ok=True)
            if installed_new and installed_bundle is not None and installed_bundle.exists():
                shutil.rmtree(installed_bundle)
            _fsync_directory(output.parent)
            return final_report
        cleanup = _conservative_media_cleanup(
            output,
            sidecar,
            bundle.bundle_id if bundle is not None else None,
        )
        return cleanup
    except (OSError, ValueError) as exc:
        if backup is not None and backup.exists():
            os.replace(backup, output)
            backup = None
        if installed_new and installed_bundle is not None and installed_bundle.exists():
            shutil.rmtree(installed_bundle)
        return ValidationReport(
            (Issue("media_publish_error", f"cannot publish media package: {exc}"),)
        )
    finally:
        if backup is not None:
            backup.unlink(missing_ok=True)


def generate_file(
    scenario_id: str,
    input_path: str | Path,
    output_path: str | Path,
    *,
    strict: bool = False,
    report_path: str | Path | None = None,
    media_source_root: str | Path | None = None,
    browser_runner: BrowserRunner = production_browser_runner,
) -> PipelineResult:
    output = Path(output_path)
    stage_root: Path | None = None
    media_bundle: MediaBundlePlan | None = None
    path_report = _path_contract_report(input_path, output_path, report_path)
    if not path_report.ok:
        return PipelineResult(path_report)
    try:
        try:
            scenario = _registry().get(scenario_id)
        except ScenarioNotFoundError:
            return _failure(
                ValidationReport(
                    (Issue("scenario_unknown", f"unknown scenario: {scenario_id}"),)
                ),
                report_path,
            )
        try:
            raw = load_structured(input_path)
            scenario.validate_input(raw)
            prepared_media = prepare_media_input(
                raw,
                source_root=(
                    Path(media_source_root).expanduser()
                    if media_source_root is not None
                    else Path(input_path).expanduser().parent
                ),
                output_root=output.expanduser().parent,
                output_name=output.name,
            )
            raw = prepared_media.payload
            media_bundle = prepared_media.bundle
            if scenario_id == "meeting-report":
                model = scenario.normalize(raw, strict_trace=strict)
            elif scenario_id == "standard":
                model = scenario.normalize(raw, strict=strict)
            else:
                model = scenario.normalize(raw)
        except InputSchemaError as exc:
            return _failure(
                ValidationReport((Issue("input_schema_invalid", str(exc)),)),
                report_path,
            )
        except (ContractError, OSError, ValueError) as exc:
            return _failure(
                ValidationReport(
                    (Issue("input_contract_error", f"input normalization failed: {exc}"),)
                ),
                report_path,
            )

        normalization_report = getattr(model, "normalization_report", ValidationReport())
        if not normalization_report.ok:
            report = (
                normalization_report.escalate(STRICT_ESCALATION_CODES)
                if strict
                else normalization_report
            )
            return _failure(report, report_path)

        try:
            deck = scenario.plan(model)
            preflight = _scenario_preflight(scenario, model, deck)
            if scenario_id == "standard" and not preflight.ok:
                return _failure(preflight, report_path, deck)
            validated = validate_deck_or_raise(
                deck,
                scenario=scenario,
                model=model,
                escalate_codes=STRICT_ESCALATION_CODES if strict else None,
            )
            html_text = render_deck(validated)
        except (KingdeeSlideError, KeyError, TypeError, ValueError) as exc:
            return _failure(
                ValidationReport(
                    (Issue("generation_contract_error", f"generation failed: {exc}"),)
                ),
                report_path,
            )

        output.parent.mkdir(parents=True, exist_ok=True)
        stage_root = Path(
            tempfile.mkdtemp(
                prefix=f".{output.stem}.stage-",
                dir=output.parent,
            )
        )
        stage_html = stage_root / output.name
        if media_bundle is not None:
            media_bundle.materialize(stage_root)
        retry_issues: list[Issue] = []
        for attempt in range(MAX_LAYOUT_RETRY_ROUNDS + 1):
            _write_temporary_html(stage_html, html_text)
            report = validated.report.merge(
                ValidationReport(tuple(retry_issues)),
                validate_html_text(html_text, deck),
                validate_media_package(stage_html, html_text),
                validate_brand_html(html_text),
                _artifact_metadata_report(html_text),
                _browser_report(stage_html, browser_runner),
            )
            if strict:
                report = report.escalate(STRICT_ESCALATION_CODES)
            if report.ok:
                break
            targets = _geometry_retry_targets(report)
            if targets is None or attempt >= MAX_LAYOUT_RETRY_ROUNDS:
                report = _write_report(report_path, report)
                return PipelineResult(report, None, deck)
            retried = _retry_layout(deck, targets, attempt + 1)
            if retried is None:
                report = _write_report(report_path, report)
                return PipelineResult(report, None, deck)
            if strict and scenario_id == "standard" and (
                _source_mapping_shape(retried) != _source_mapping_shape(deck)
            ):
                return _failure(
                    report.merge(
                        ValidationReport(
                            (
                                Issue(
                                    "strict_retry_source_mapping_changed",
                                    (
                                        "strict geometry retry cannot change "
                                        "slide, component, or source mapping shape"
                                    ),
                                ),
                            )
                        )
                    ),
                    report_path,
                    deck,
                )
            deck = retried
            try:
                preflight = _scenario_preflight(scenario, model, deck)
                if scenario_id == "standard" and not preflight.ok:
                    return _failure(preflight, report_path, deck)
                validated = validate_deck_or_raise(
                    deck,
                    scenario=scenario,
                    model=model,
                    escalate_codes=STRICT_ESCALATION_CODES if strict else None,
                )
                html_text = render_deck(validated)
            except (KingdeeSlideError, KeyError, TypeError, ValueError) as exc:
                return _failure(
                    ValidationReport(
                        (
                            Issue(
                                "generation_contract_error",
                                f"generation failed after layout retry: {exc}",
                            ),
                        )
                    ),
                    report_path,
                    deck,
                )
            retry_issues.append(
                Issue(
                    "layout_retry_applied",
                    f"applied bounded layout retry round {attempt + 1}",
                    "warning",
                )
            )
        with _output_lock(output):
            publish_report = _publish_staged_package(
                output,
                stage_html,
                stage_root,
                html_text,
                media_bundle,
            )
        report = report.merge(publish_report)
        if not report.ok:
            return PipelineResult(_write_report(report_path, report), None, deck)
        evidence = artifact_evidence(output, html_text, origin="generate")
        coverage_matrix = deck.metadata.get("source_trace_coverage_matrix")
        if isinstance(coverage_matrix, dict):
            evidence["source_trace_coverage_matrix"] = coverage_matrix
        media = media_evidence(output, html_text)
        if media is not None:
            evidence["media"] = media
        report = _write_report(report_path, report, evidence)
        return PipelineResult(report, output, deck)
    except OSError as exc:
        return _failure(
            ValidationReport((Issue("pipeline_io_error", f"pipeline I/O failed: {exc}"),)),
            report_path,
        )
    finally:
        if stage_root is not None and stage_root.exists():
            shutil.rmtree(stage_root)


def validate_artifact_file(
    path: str | Path,
    *,
    strict: bool = False,
    report_path: str | Path | None = None,
    browser_runner: BrowserRunner = production_browser_runner,
) -> PipelineResult:
    artifact = Path(path)
    if report_path is not None and _paths_alias(artifact, report_path):
        return PipelineResult(
            ValidationReport(
                (Issue("path_alias", "artifact and report paths must not alias"),)
            )
        )
    if not artifact.is_file():
        return _failure(
            ValidationReport(
                (Issue("artifact_missing", f"HTML artifact not found: {artifact}"),)
            ),
            report_path,
        )
    try:
        html_text = artifact.read_text(encoding="utf-8")
    except OSError as exc:
        return _failure(
            ValidationReport(
                (Issue("artifact_read_error", f"cannot read HTML artifact: {exc}"),)
            ),
            report_path,
        )
    report = validate_html_text(html_text).merge(
        validate_media_package(artifact, html_text),
        validate_brand_html(html_text),
        _artifact_metadata_report(html_text),
        _browser_report(artifact, browser_runner),
    )
    if strict:
        report = report.escalate(STRICT_ESCALATION_CODES)
    evidence = artifact_evidence(artifact, html_text, origin="validate")
    media = media_evidence(artifact, html_text)
    if media is not None:
        evidence["media"] = media
    report = _write_report(report_path, report, evidence)
    return PipelineResult(report, artifact if report.ok else None)
