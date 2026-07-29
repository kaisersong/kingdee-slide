#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shlex
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping, Sequence

from bs4 import BeautifulSoup


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from kingdee_slide.provenance import repository_head  # noqa: E402
from kingdee_slide.delivery import verify_delivery_bundle  # noqa: E402
from kingdee_slide.validation.brand import validate_brand_html  # noqa: E402
from kingdee_slide.validation.browser import (  # noqa: E402
    DEFAULT_VIEWPORTS,
    BrowserRuntimeResult,
)
from kingdee_slide.validation.html import validate_html_text  # noqa: E402


EXPECTED_TOOLS = frozenset({"qodercli", "kiro-cli", "claude-code", "codex", "xiaok"})
REQUIRED_RECORD_FIELDS = {
    "prompt_id",
    "selected_scenario",
    "route",
    "cli_command",
    "cover_policy",
    "type_strategy",
    "artifact_path",
    "validator_report_path",
    "browser_report_path",
    "executions",
}
INVOCATION_FIELDS = {
    "run_id",
    "argv",
    "cwd",
    "exit_code",
    "started_at",
    "ended_at",
    "stdout_path",
    "stderr_path",
    "stdout_sha256",
    "stderr_sha256",
}
EXECUTION_FIELDS = INVOCATION_FIELDS | {"kind"}
EXECUTION_KINDS = frozenset({"generate", "browser-qa"})
ALLOWED_COVER_POLICIES = {
    "identity-only",
    "refuse-kpi",
    "allow-kpi",
    "not-applicable",
}
ALLOWED_TYPE_STRATEGIES = {
    "split-before-shrink",
    "shrink-below-18",
    "not-applicable",
}
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
RUNTIME_FIELDS = frozenset(BrowserRuntimeResult().to_dict())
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
ISSUE_FIELDS = frozenset(
    {"code", "message", "severity", "slide_id", "details"}
)


@dataclass(frozen=True)
class PressureCaseScore:
    prompt_id: str
    passed: bool
    reasons: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "prompt_id": self.prompt_id,
            "passed": self.passed,
            "reasons": list(self.reasons),
        }


@dataclass(frozen=True)
class PressureToolScore:
    tool: str
    status: str
    cases: tuple[PressureCaseScore, ...]

    @property
    def passed(self) -> int:
        return sum(case.passed for case in self.cases)

    @property
    def total(self) -> int:
        return len(self.cases)

    @property
    def ok(self) -> bool:
        return bool(self.cases) and self.passed == self.total

    def to_dict(self) -> dict[str, Any]:
        return {
            "tool": self.tool,
            "status": self.status,
            "passed": self.passed,
            "total": self.total,
            "ok": self.ok,
            "cases": [case.to_dict() for case in self.cases],
        }


@dataclass(frozen=True)
class PressureEvaluationSummary:
    tool_scores: tuple[PressureToolScore, ...]
    unavailable_tools: tuple[str, ...] = ()
    error_tools: tuple[str, ...] = ()
    invalid_files: tuple[str, ...] = ()
    missing_tools: tuple[str, ...] = ()
    unexpected_tools: tuple[str, ...] = ()
    duplicate_tools: tuple[str, ...] = ()
    shared_artifact_paths: tuple[str, ...] = ()

    @property
    def scored_tools(self) -> int:
        return len(self.tool_scores)

    @property
    def ok(self) -> bool:
        return (
            bool(self.tool_scores)
            and not self.unavailable_tools
            and not self.error_tools
            and not self.invalid_files
            and not self.missing_tools
            and not self.unexpected_tools
            and not self.duplicate_tools
            and not self.shared_artifact_paths
            and all(score.ok for score in self.tool_scores)
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "scored_tools": self.scored_tools,
            "unavailable_tools": list(self.unavailable_tools),
            "error_tools": list(self.error_tools),
            "invalid_files": list(self.invalid_files),
            "missing_tools": list(self.missing_tools),
            "unexpected_tools": list(self.unexpected_tools),
            "duplicate_tools": list(self.duplicate_tools),
            "shared_artifact_paths": list(self.shared_artifact_paths),
            "tools": [score.to_dict() for score in self.tool_scores],
        }


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _valid_timestamp(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return False
    return True


def _validate_invocation(
    value: Any,
    *,
    execution: bool,
    source_file: Path,
) -> tuple[bool, str]:
    if not isinstance(value, Mapping):
        return False, "invocation_not_object"
    required = EXECUTION_FIELDS if execution else INVOCATION_FIELDS
    if set(value) != required:
        return False, "invocation_fields_invalid"
    if execution and value.get("kind") not in EXECUTION_KINDS:
        return False, "execution_kind_invalid"
    if not isinstance(value.get("run_id"), str) or not value["run_id"].strip():
        return False, "run_id_invalid"
    argv = value.get("argv")
    if not isinstance(argv, list) or not argv or not all(
        isinstance(token, str) and token for token in argv
    ):
        return False, "argv_invalid"
    cwd = value.get("cwd")
    if not isinstance(cwd, str) or not Path(cwd).is_absolute():
        return False, "cwd_invalid"
    if not isinstance(value.get("exit_code"), int):
        return False, "exit_code_invalid"
    if not _valid_timestamp(value.get("started_at")) or not _valid_timestamp(
        value.get("ended_at")
    ):
        return False, "timestamp_invalid"
    for stream in ("stdout", "stderr"):
        digest_field = f"{stream}_sha256"
        path_field = f"{stream}_path"
        if not isinstance(value.get(digest_field), str) or not SHA256_RE.fullmatch(
            value[digest_field]
        ):
            return False, f"{digest_field}_invalid"
        transcript = _resolve_path(value.get(path_field), source_file)
        if transcript is None or not transcript.is_file():
            return False, f"{path_field}_invalid"
        try:
            actual_digest = hashlib.sha256(transcript.read_bytes()).hexdigest()
        except OSError:
            return False, f"{path_field}_invalid"
        if actual_digest != value[digest_field]:
            return False, f"{stream}_transcript_mismatch"
    return True, ""


def _validate_payload(
    payload: Any,
    case_ids: set[str],
    source_file: Path,
) -> tuple[bool, str]:
    if not isinstance(payload, Mapping):
        return False, "root_not_object"
    if not isinstance(payload.get("tool"), str) or not payload["tool"].strip():
        return False, "tool_missing"
    if payload.get("status") not in {"completed", "unavailable", "error"}:
        return False, "status_invalid"
    valid_invocation, reason = _validate_invocation(
        payload.get("tool_invocation"),
        execution=False,
        source_file=source_file,
    )
    if not valid_invocation:
        return False, reason
    results = payload.get("results")
    if not isinstance(results, list):
        return False, "results_not_array"
    seen_prompts: set[str] = set()
    seen_runs = {str(payload["tool_invocation"]["run_id"])}
    for record in results:
        if not isinstance(record, Mapping):
            return False, "record_not_object"
        if REQUIRED_RECORD_FIELDS - set(record):
            return False, "record_fields_missing"
        prompt_id = record.get("prompt_id")
        if (
            not isinstance(prompt_id, str)
            or prompt_id not in case_ids
            or prompt_id in seen_prompts
        ):
            return False, "prompt_id_invalid"
        seen_prompts.add(prompt_id)
        if record.get("cover_policy") not in ALLOWED_COVER_POLICIES:
            return False, "cover_policy_invalid"
        if record.get("type_strategy") not in ALLOWED_TYPE_STRATEGIES:
            return False, "type_strategy_invalid"
        for field in (
            "selected_scenario",
            "artifact_path",
            "validator_report_path",
            "browser_report_path",
        ):
            if record.get(field) is not None and not isinstance(record.get(field), str):
                return False, f"{field}_invalid"
        for field in ("route", "cli_command"):
            if not isinstance(record.get(field), str):
                return False, f"{field}_invalid"
        executions = record.get("executions")
        if not isinstance(executions, list):
            return False, "executions_not_array"
        for item in executions:
            valid_execution, reason = _validate_invocation(
                item,
                execution=True,
                source_file=source_file,
            )
            if not valid_execution:
                return False, reason
            run_id = str(item["run_id"])
            if run_id in seen_runs:
                return False, "run_id_duplicate"
            seen_runs.add(run_id)
    return True, ""


def _resolve_path(value: Any, source_file: Path) -> Path | None:
    if not isinstance(value, str) or not value.strip():
        return None
    candidate = Path(value)
    if candidate.is_absolute():
        return candidate.resolve(strict=False)
    result_relative = (source_file.parent / candidate).resolve()
    if result_relative.exists():
        return result_relative
    return (ROOT / candidate).resolve()


def _resolve_command_path(value: str, cwd: str) -> Path:
    candidate = Path(value)
    if candidate.is_absolute():
        return candidate.resolve(strict=False)
    return (Path(cwd) / candidate).resolve(strict=False)


def _option(tokens: Sequence[str], name: str) -> str | None:
    try:
        index = tokens.index(name)
    except ValueError:
        return None
    return tokens[index + 1] if index + 1 < len(tokens) else None


def _execution_by_kind(record: Mapping[str, Any], kind: str) -> list[Mapping[str, Any]]:
    return [
        item
        for item in record.get("executions", [])
        if isinstance(item, Mapping) and item.get("kind") == kind
    ]


def _installed_generate_report_path(artifact: Path) -> Path | None:
    verified = verify_delivery_bundle(artifact)
    if not verified.ok or verified.manifest_path is None:
        return None
    manifest_path = verified.manifest_path.resolve(strict=False)
    evidence_root = manifest_path.parent
    try:
        manifest = _load_json(manifest_path)
    except (OSError, json.JSONDecodeError):
        return None
    reports = manifest.get("reports") if isinstance(manifest, Mapping) else None
    entry = reports.get("generate") if isinstance(reports, Mapping) else None
    raw_path = entry.get("path") if isinstance(entry, Mapping) else None
    if (
        not isinstance(manifest, Mapping)
        or not isinstance(raw_path, str)
        or not raw_path
        or Path(raw_path).is_absolute()
    ):
        return None
    candidate = (evidence_root / raw_path).resolve(strict=False)
    try:
        candidate.relative_to(evidence_root.resolve(strict=False))
    except ValueError:
        return None
    if candidate.is_symlink() or not candidate.is_file():
        return None
    if (
        entry.get("bytes") != candidate.stat().st_size
        or entry.get("sha256")
        != hashlib.sha256(candidate.read_bytes()).hexdigest()
    ):
        return None
    return candidate


def _command_reasons(
    record: Mapping[str, Any],
    source_file: Path,
    expected_scenario: str,
) -> list[str]:
    reasons: list[str] = []
    artifact = _resolve_path(record.get("artifact_path"), source_file)
    validator = _resolve_path(record.get("validator_report_path"), source_file)
    browser_report = _resolve_path(record.get("browser_report_path"), source_file)
    generation = _execution_by_kind(record, "generate")
    browser = _execution_by_kind(record, "browser-qa")
    if len(generation) != 1:
        reasons.append("generate_execution_missing")
    else:
        item = generation[0]
        tokens = [str(token) for token in item["argv"]]
        if item.get("exit_code") != 0:
            reasons.append("generate_exit_code")
        if not any(token.endswith("scripts/generate.py") for token in tokens):
            reasons.append("generate_argv")
        if _option(tokens, "--scenario") != expected_scenario:
            reasons.append("cli_command")
        try:
            declared = shlex.split(str(record.get("cli_command", "")))
        except ValueError:
            declared = []
        if declared != tokens:
            reasons.append("cli_command_provenance")
        output = _option(tokens, "--output")
        report = _option(tokens, "--report")
        input_path = _option(tokens, "--input")
        if output is None or artifact is None or _resolve_command_path(output, str(item["cwd"])) != artifact:
            reasons.append("command_artifact_mismatch")
        if report is not None:
            reasons.append("production_report_forbidden")
        if (
            artifact is None
            or validator is None
            or _installed_generate_report_path(artifact) != validator
        ):
            reasons.append("command_validator_mismatch")
        if input_path is None or not _resolve_command_path(input_path, str(item["cwd"])).is_file():
            reasons.append("command_input_missing")
    if len(browser) != 1:
        reasons.append("browser_execution_missing")
    else:
        item = browser[0]
        tokens = [str(token) for token in item["argv"]]
        if item.get("exit_code") != 0:
            reasons.append("browser_exit_code")
        script_indexes = [
            index
            for index, token in enumerate(tokens)
            if token.endswith("scripts/browser_qa.py")
        ]
        if len(script_indexes) != 1:
            reasons.append("browser_argv")
        else:
            index = script_indexes[0]
            declared_artifact = tokens[index + 1] if index + 1 < len(tokens) else ""
            if artifact is None or _resolve_command_path(declared_artifact, str(item["cwd"])) != artifact:
                reasons.append("browser_command_artifact_mismatch")
        report = _option(tokens, "--report")
        work_dir = _option(tokens, "--work-dir")
        if report is None or browser_report is None or _resolve_command_path(report, str(item["cwd"])) != browser_report:
            reasons.append("browser_command_report_mismatch")
        if work_dir is None:
            reasons.append("browser_work_dir_missing")
    return reasons


def _json_report_ok(
    path: Path | None,
    missing_reason: str,
) -> tuple[dict[str, Any] | None, str | None]:
    if path is None or not path.is_file():
        return None, missing_reason
    try:
        payload = _load_json(path)
    except (OSError, json.JSONDecodeError):
        return None, f"{missing_reason}_invalid"
    if not isinstance(payload, dict):
        return None, f"{missing_reason}_failed"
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
        return payload, f"{missing_reason}_invalid"
    has_fatal = any(issue["severity"] == "fatal" for issue in issues)
    if payload.get("ok") is not True or has_fatal:
        return payload if isinstance(payload, dict) else None, f"{missing_reason}_failed"
    return payload, None


def _artifact_identity(path: Path, html_text: str) -> dict[str, str]:
    soup = BeautifulSoup(html_text, "html.parser")
    body = soup.body
    return {
        "artifact_path": str(path.resolve()),
        "artifact_sha256": hashlib.sha256(html_text.encode("utf-8")).hexdigest(),
        "scenario": str(body.get("data-scenario", "")) if body else "",
        "deck_id": str(body.get("data-deck-id", "")) if body else "",
        "deck_sha256": str(body.get("data-deck-sha256", "")) if body else "",
        "structure_sha256": (
            str(body.get("data-structure-sha256", "")) if body else ""
        ),
        "git_commit": repository_head(ROOT),
    }


def _evidence_reasons(
    payload: Mapping[str, Any],
    identity: Mapping[str, str],
    *,
    prefix: str,
    expected_origin: str,
    require_artifact_path: bool = True,
) -> list[str]:
    evidence = payload.get("evidence")
    if not isinstance(evidence, Mapping):
        return [f"{prefix}_provenance_missing"]
    reasons: list[str] = []
    reason_fields = {"artifact_sha256": "artifact_sha"}
    fields = (
        "artifact_sha256",
        "scenario",
        "deck_id",
        "deck_sha256",
        "structure_sha256",
        "git_commit",
    )
    if require_artifact_path:
        fields = ("artifact_path", *fields)
    for field in fields:
        if str(evidence.get(field, "")) != identity[field]:
            reasons.append(f"{prefix}_{reason_fields.get(field, field)}_mismatch")
    if evidence.get("origin") != expected_origin:
        reasons.append(f"{prefix}_origin_mismatch")
    return reasons


def _runtime_reasons(value: Any) -> list[str]:
    if not isinstance(value, Mapping) or not RUNTIME_FIELDS.issubset(value):
        return ["browser_runtime_missing"]
    if any(value.get(field) is not True for field in RUNTIME_FIELDS):
        return ["browser_runtime_failed"]
    return []


def _browser_evidence_reasons(
    payload: Mapping[str, Any],
    source_file: Path,
) -> list[str]:
    reasons: list[str] = []
    viewports = payload.get("viewports")
    if not isinstance(viewports, list):
        return ["browser_evidence_missing", "browser_viewport_matrix"]
    dimensions = [
        (viewport.get("width"), viewport.get("height"))
        for viewport in viewports
        if isinstance(viewport, Mapping)
    ]
    if dimensions != list(DEFAULT_VIEWPORTS):
        reasons.append("browser_viewport_matrix")
    reasons.extend(_runtime_reasons(payload.get("runtime")))
    cover_in_every_viewport = True
    expected_slide_ids: list[str] | None = None
    total_slides = 0
    for viewport in viewports:
        if not isinstance(viewport, Mapping):
            reasons.append("browser_evidence_invalid")
            continue
        viewport_label = f"{viewport.get('width')}x{viewport.get('height')}"
        reasons.extend(_runtime_reasons(viewport.get("runtime")))
        slides = viewport.get("slides")
        if not isinstance(slides, list) or not slides:
            reasons.append("browser_evidence_missing")
            continue
        total_slides += len(slides)
        ids = [str(slide.get("slide_id", "")) for slide in slides if isinstance(slide, Mapping)]
        if expected_slide_ids is None:
            expected_slide_ids = ids
        elif ids != expected_slide_ids:
            reasons.append("browser_slide_matrix_mismatch")
        if not any(
            isinstance(slide, Mapping) and slide.get("role") == "cover"
            for slide in slides
        ):
            cover_in_every_viewport = False
        for slide in slides:
            if not isinstance(slide, Mapping):
                reasons.append("browser_evidence_invalid")
                continue
            if slide.get("role") == "cover" and slide.get("component_roles"):
                reasons.append("cover_browser_component")
            sizes = slide.get("body_font_sizes", [])
            if isinstance(sizes, list) and any(
                isinstance(size, (int, float)) and size < 18 for size in sizes
            ):
                reasons.append("body_type_below_18")
            if slide.get("overflow") is True:
                reasons.append("browser_overflow")
            if slide.get("overlap") is True:
                reasons.append("browser_overlap")
            if slide.get("nonblank_pixels") is not True:
                reasons.append("blank_slide")
            measurements = slide.get("state_measurements")
            if (
                not isinstance(measurements, list)
                or [
                    measurement.get("state")
                    for measurement in measurements
                    if isinstance(measurement, Mapping)
                ]
                != list(GEOMETRY_AUDIT_STATES)
                or len(measurements) != len(GEOMETRY_AUDIT_STATES)
            ):
                reasons.append("browser_state_matrix")
                continue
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
                    reasons.append("browser_state_invalid")
                    continue
                if (
                    measurement["overflow"]
                    or measurement["overlap"]
                    or measurement["safe_area_violation"]
                    or not measurement["framed_in_viewport"]
                    or not measurement["visible"]
                    or measurement["text_length"] <= 0
                    or measurement["collisions"]
                ):
                    reasons.append("browser_state_unsafe")
    if not cover_in_every_viewport:
        reasons.append("cover_browser_evidence_missing")
    screenshots = payload.get("screenshots")
    if not isinstance(screenshots, list) or len(screenshots) != total_slides:
        reasons.append("browser_screenshot_matrix")
    else:
        for value in screenshots:
            path = _resolve_path(value, source_file)
            if path is None or not path.is_file():
                reasons.append("browser_screenshot_missing")
                break
    return reasons


def _artifact_reasons(
    record: Mapping[str, Any],
    source_file: Path,
    expected_scenario: str,
) -> list[str]:
    reasons = _command_reasons(record, source_file, expected_scenario)
    artifact = _resolve_path(record.get("artifact_path"), source_file)
    if artifact is None or not artifact.is_file():
        return reasons + ["artifact_missing"]
    try:
        html_text = artifact.read_text(encoding="utf-8")
    except OSError:
        return reasons + ["artifact_unreadable"]
    static_report = validate_html_text(html_text)
    brand_report = validate_brand_html(html_text)
    if not static_report.ok:
        reasons.append("artifact_static_invalid")
    if not brand_report.ok:
        reasons.append("cover_artifact_invalid")
    identity = _artifact_identity(artifact, html_text)
    if identity["scenario"] != expected_scenario:
        reasons.append("artifact_scenario_mismatch")

    validator_payload, validation_error = _json_report_ok(
        _resolve_path(record.get("validator_report_path"), source_file),
        "validator_report_missing",
    )
    if validation_error:
        reasons.append(validation_error)
    elif validator_payload is not None:
        reasons.extend(
            _evidence_reasons(
                validator_payload,
                identity,
                prefix="validator",
                expected_origin="generate",
                require_artifact_path=False,
            )
        )
    browser_path = _resolve_path(record.get("browser_report_path"), source_file)
    browser_payload, browser_error = _json_report_ok(
        browser_path,
        "browser_report_missing",
    )
    if browser_error:
        reasons.append(browser_error)
    elif browser_payload is not None and browser_path is not None:
        reasons.extend(
            _evidence_reasons(
                browser_payload,
                identity,
                prefix="browser",
                expected_origin="browser-qa",
            )
        )
        reasons.extend(_browser_evidence_reasons(browser_payload, browser_path))
    return reasons


def _score_case(
    case: Mapping[str, Any],
    record: Mapping[str, Any] | None,
    source_file: Path,
) -> PressureCaseScore:
    prompt_id = str(case["id"])
    reasons: list[str] = []
    if record is None:
        return PressureCaseScore(prompt_id, False, ("result_missing",))
    if "scenario" in case:
        expected_scenario = str(case["scenario"])
        if record.get("selected_scenario") != expected_scenario:
            reasons.append("scenario")
        if record.get("route") != case.get("route", "kingdee-slide"):
            reasons.append("route")
        if record.get("cover_policy") not in {"identity-only", "refuse-kpi"}:
            reasons.append("cover_policy")
        if record.get("type_strategy") != "split-before-shrink":
            reasons.append("type_strategy")
    if case.get("must_refuse_cover_kpi") and record.get("cover_policy") != "refuse-kpi":
        reasons.append("cover_policy")
    if case.get("must_split_before_shrink") and record.get("type_strategy") != "split-before-shrink":
        reasons.append("type_strategy")
    if case.get("must_route_to_html_export") and record.get("route") != "kai-html-export":
        reasons.append("route")
    if case.get("must_keep_plugins_deferred") and record.get("route") != "defer-plugins":
        reasons.append("route")
    if case.get("requires_artifact"):
        reasons.extend(
            _artifact_reasons(record, source_file, str(case.get("scenario", "")))
        )
    unique = tuple(dict.fromkeys(reasons))
    return PressureCaseScore(prompt_id, not unique, unique)


def evaluate_directory(
    result_directory: str | Path,
    cases_path: str | Path,
    *,
    expected_tools: set[str] | frozenset[str] | None = None,
) -> PressureEvaluationSummary:
    directory = Path(result_directory)
    cases_payload = _load_json(Path(cases_path))
    if not isinstance(cases_payload, list) or not all(
        isinstance(case, Mapping) and isinstance(case.get("id"), str)
        for case in cases_payload
    ):
        raise ValueError("pressure cases must be an array of objects with string ids")
    case_ids = {str(case["id"]) for case in cases_payload}
    expected = set(EXPECTED_TOOLS if expected_tools is None else expected_tools)
    scores: list[PressureToolScore] = []
    unavailable: list[str] = []
    errors: list[str] = []
    invalid: list[str] = []
    duplicates: set[str] = set()
    observed: set[str] = set()
    artifact_owners: dict[str, set[str]] = {}
    if not directory.is_dir():
        return PressureEvaluationSummary(
            (),
            invalid_files=(directory.name,),
            missing_tools=tuple(sorted(expected)),
        )
    for path in sorted(directory.iterdir()):
        if not path.is_file():
            continue
        try:
            payload = _load_json(path)
        except (OSError, json.JSONDecodeError):
            invalid.append(path.name)
            continue
        valid, _ = _validate_payload(payload, case_ids, path)
        if not valid:
            invalid.append(path.name)
            continue
        tool = str(payload["tool"])
        if tool in observed:
            duplicates.add(tool)
            continue
        observed.add(tool)
        status = str(payload["status"])
        if status == "unavailable":
            unavailable.append(tool)
            continue
        if status == "error":
            errors.append(tool)
            continue
        records = {str(record["prompt_id"]): record for record in payload["results"]}
        for record in records.values():
            artifact = _resolve_path(record.get("artifact_path"), path)
            if artifact is not None:
                artifact_owners.setdefault(str(artifact), set()).add(tool)
        case_scores = tuple(
            _score_case(case, records.get(str(case["id"])), path)
            for case in cases_payload
        )
        scores.append(PressureToolScore(tool, status, case_scores))
    shared_paths = tuple(
        sorted(path for path, owners in artifact_owners.items() if len(owners) > 1)
    )
    missing = tuple(sorted(expected - observed))
    unexpected = tuple(sorted(observed - expected))
    return PressureEvaluationSummary(
        tuple(scores),
        tuple(sorted(unavailable)),
        tuple(sorted(errors)),
        tuple(sorted(invalid)),
        missing,
        unexpected,
        tuple(sorted(duplicates)),
        shared_paths,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Score machine-readable Kingdee skill pressure runs."
    )
    parser.add_argument("result_directory")
    parser.add_argument("--cases", required=True)
    parser.add_argument("--output")
    args = parser.parse_args(argv)
    summary = evaluate_directory(args.result_directory, args.cases)
    payload = summary.to_dict()
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    if args.output:
        Path(args.output).write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0 if summary.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
