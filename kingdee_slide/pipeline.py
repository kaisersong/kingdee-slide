from __future__ import annotations

import os
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from bs4 import BeautifulSoup

from kingdee_slide.brand.contract import KINGDEE_BRAND
from kingdee_slide.errors import (
    ContractError,
    InputSchemaError,
    KingdeeSlideError,
    ScenarioNotFoundError,
)
from kingdee_slide.io import load_structured, write_json_atomic
from kingdee_slide.ir import KingdeeDeck, Slide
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
    {"occupancy_underuse", "browser_overflow", "element_overlap", "empty_grid_slot"}
)
MAX_LAYOUT_RETRY_ROUNDS = 2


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
    if brand_contract != KINGDEE_BRAND.id:
        issues.append(
            Issue(
                "manifest_mismatch",
                f"brand contract mismatch: {brand_contract or '<missing>'}",
                "warning",
            )
        )
    trace_status = str(body.get("data-source-trace-status", ""))
    if trace_status == "missing":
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


def _geometry_retry_slide_ids(report: ValidationReport) -> set[str] | None:
    fatal_codes = {issue.code for issue in report.fatal}
    if not fatal_codes or not fatal_codes.issubset(GEOMETRY_RETRY_CODES):
        return None
    return {issue.slide_id for issue in report.fatal if issue.slide_id}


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


def _retry_layout(
    deck: KingdeeDeck,
    slide_ids: set[str],
    round_number: int,
) -> KingdeeDeck | None:
    selected = slide_ids or {slide.id for slide in deck.slides if slide.role == "content"}
    changed = False
    slides: list[Slide] = []
    for slide in deck.slides:
        if slide.id not in selected or slide.role != "content":
            slides.append(slide)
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


def _write_temporary_html(path: Path, html_text: str) -> None:
    with path.open("w", encoding="utf-8") as handle:
        handle.write(html_text)
        handle.flush()
        os.fsync(handle.fileno())


def generate_file(
    scenario_id: str,
    input_path: str | Path,
    output_path: str | Path,
    *,
    strict: bool = False,
    report_path: str | Path | None = None,
    browser_runner: BrowserRunner = production_browser_runner,
) -> PipelineResult:
    output = Path(output_path)
    temporary: Path | None = None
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
            if scenario_id == "meeting-report":
                model = scenario.normalize(raw, strict_trace=strict)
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
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=f"{output.name}.", suffix=".tmp.html", dir=output.parent
        )
        temporary = Path(temporary_name)
        os.close(descriptor)
        retry_issues: list[Issue] = []
        for attempt in range(MAX_LAYOUT_RETRY_ROUNDS + 1):
            _write_temporary_html(temporary, html_text)
            report = validated.report.merge(
                ValidationReport(tuple(retry_issues)),
                validate_html_text(html_text, deck),
                validate_brand_html(html_text),
                _artifact_metadata_report(html_text),
                _browser_report(temporary, browser_runner),
            )
            if strict:
                report = report.escalate(STRICT_ESCALATION_CODES)
            if report.ok:
                break
            slide_ids = _geometry_retry_slide_ids(report)
            if slide_ids is None or attempt >= MAX_LAYOUT_RETRY_ROUNDS:
                report = _write_report(report_path, report)
                return PipelineResult(report, None, deck)
            retried = _retry_layout(deck, slide_ids, attempt + 1)
            if retried is None:
                report = _write_report(report_path, report)
                return PipelineResult(report, None, deck)
            deck = retried
            try:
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
        report = _write_report(
            report_path,
            report,
            artifact_evidence(output, html_text, origin="generate"),
        )
        os.replace(temporary, output)
        temporary = None
        return PipelineResult(report, output, deck)
    except OSError as exc:
        return _failure(
            ValidationReport((Issue("pipeline_io_error", f"pipeline I/O failed: {exc}"),)),
            report_path,
        )
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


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
        validate_brand_html(html_text),
        _artifact_metadata_report(html_text),
        _browser_report(artifact, browser_runner),
    )
    if strict:
        report = report.escalate(STRICT_ESCALATION_CODES)
    report = _write_report(
        report_path,
        report,
        artifact_evidence(artifact, html_text, origin="validate"),
    )
    return PipelineResult(report, artifact if report.ok else None)
