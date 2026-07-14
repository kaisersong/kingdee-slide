from __future__ import annotations

import os
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from bs4 import BeautifulSoup

from kingdee_slide.brand.contract import KINGDEE_BRAND
from kingdee_slide.errors import ContractError, KingdeeSlideError, ScenarioNotFoundError
from kingdee_slide.io import load_structured, write_json_atomic
from kingdee_slide.ir import KingdeeDeck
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
    "source_trace_missing",
    "source_missing",
    "source_unverified",
    "manifest_mismatch",
    "unsupported_scenario",
    "unsupported_policy_version",
}
SUPPORTED_SCENARIOS = frozenset({"standard", "meeting-report"})
SUPPORTED_POLICY_VERSION = "1"


@dataclass(frozen=True)
class PipelineResult:
    report: ValidationReport
    output_path: Path | None = None
    deck: KingdeeDeck | None = None

    @property
    def ok(self) -> bool:
        return self.report.ok


def _registry() -> ScenarioRegistry:
    registry = ScenarioRegistry()
    registry.register(STANDARD_SCENARIO.id, STANDARD_SCENARIO)
    registry.register(MEETING_REPORT_SCENARIO.id, MEETING_REPORT_SCENARIO)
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


def _write_report(path: str | Path | None, report: ValidationReport) -> ValidationReport:
    if path is None:
        return report
    try:
        write_json_atomic(path, report.to_dict())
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
            if scenario_id == "meeting-report":
                model = scenario.normalize(raw, strict_trace=strict)
            else:
                model = scenario.normalize(raw)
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
            scenario_report = scenario.validate(model, deck)
            validated = validate_deck_or_raise(
                deck,
                scenario_report,
                STRICT_ESCALATION_CODES if strict else None,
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
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(html_text)
            handle.flush()
            os.fsync(handle.fileno())

        report = validated.report.merge(
            validate_html_text(html_text, deck),
            validate_brand_html(html_text),
            _artifact_metadata_report(html_text),
            _browser_report(temporary, browser_runner),
        )
        if strict:
            report = report.escalate(STRICT_ESCALATION_CODES)
        report = _write_report(report_path, report)
        if not report.ok:
            return PipelineResult(report, None, deck)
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
    report = _write_report(report_path, report)
    return PipelineResult(report, artifact if report.ok else None)
