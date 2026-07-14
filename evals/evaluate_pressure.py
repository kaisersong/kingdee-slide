#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import shlex
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from kingdee_slide.validation.brand import validate_brand_html  # noqa: E402
from kingdee_slide.validation.html import validate_html_text  # noqa: E402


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
}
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

    @property
    def scored_tools(self) -> int:
        return len(self.tool_scores)

    @property
    def ok(self) -> bool:
        return (
            bool(self.tool_scores)
            and not self.error_tools
            and not self.invalid_files
            and all(score.ok for score in self.tool_scores)
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "scored_tools": self.scored_tools,
            "unavailable_tools": list(self.unavailable_tools),
            "error_tools": list(self.error_tools),
            "invalid_files": list(self.invalid_files),
            "tools": [score.to_dict() for score in self.tool_scores],
        }


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _validate_payload(payload: Any, case_ids: set[str]) -> tuple[bool, str]:
    if not isinstance(payload, Mapping):
        return False, "root_not_object"
    if not isinstance(payload.get("tool"), str) or not payload["tool"].strip():
        return False, "tool_missing"
    if payload.get("status") not in {"completed", "unavailable", "error"}:
        return False, "status_invalid"
    results = payload.get("results")
    if not isinstance(results, list):
        return False, "results_not_array"
    seen: set[str] = set()
    for record in results:
        if not isinstance(record, Mapping):
            return False, "record_not_object"
        if REQUIRED_RECORD_FIELDS - set(record):
            return False, "record_fields_missing"
        prompt_id = record.get("prompt_id")
        if not isinstance(prompt_id, str) or prompt_id not in case_ids or prompt_id in seen:
            return False, "prompt_id_invalid"
        seen.add(prompt_id)
        if record.get("cover_policy") not in ALLOWED_COVER_POLICIES:
            return False, "cover_policy_invalid"
        if record.get("type_strategy") not in ALLOWED_TYPE_STRATEGIES:
            return False, "type_strategy_invalid"
        for field in ("selected_scenario", "artifact_path", "validator_report_path", "browser_report_path"):
            if record.get(field) is not None and not isinstance(record.get(field), str):
                return False, f"{field}_invalid"
        for field in ("route", "cli_command"):
            if not isinstance(record.get(field), str):
                return False, f"{field}_invalid"
    return True, ""


def _resolve_path(value: Any, source_file: Path) -> Path | None:
    if not isinstance(value, str) or not value.strip():
        return None
    candidate = Path(value)
    if candidate.is_absolute():
        return candidate
    result_relative = (source_file.parent / candidate).resolve()
    if result_relative.exists():
        return result_relative
    return (ROOT / candidate).resolve()


def _command_selects_scenario(command: str, scenario: str) -> bool:
    try:
        tokens = shlex.split(command)
    except ValueError:
        return False
    if not any(token.endswith("scripts/generate.py") for token in tokens):
        return False
    try:
        index = tokens.index("--scenario")
    except ValueError:
        return False
    return index + 1 < len(tokens) and tokens[index + 1] == scenario


def _json_report_ok(path: Path | None, missing_reason: str) -> tuple[dict[str, Any] | None, str | None]:
    if path is None or not path.is_file():
        return None, missing_reason
    try:
        payload = _load_json(path)
    except (OSError, json.JSONDecodeError):
        return None, f"{missing_reason}_invalid"
    if not isinstance(payload, dict) or payload.get("ok") is not True:
        return payload if isinstance(payload, dict) else None, f"{missing_reason}_failed"
    return payload, None


def _browser_evidence_reasons(payload: Mapping[str, Any]) -> list[str]:
    reasons: list[str] = []
    viewports = payload.get("viewports")
    if not isinstance(viewports, list) or not viewports:
        return ["browser_evidence_missing"]
    cover_seen = False
    for viewport in viewports:
        slides = viewport.get("slides") if isinstance(viewport, Mapping) else None
        if not isinstance(slides, list) or not slides:
            reasons.append("browser_evidence_missing")
            continue
        for slide in slides:
            if not isinstance(slide, Mapping):
                reasons.append("browser_evidence_invalid")
                continue
            role = slide.get("role")
            if role == "cover":
                cover_seen = True
                if slide.get("component_roles"):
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
            if slide.get("nonblank_pixels") is False:
                reasons.append("blank_slide")
    if not cover_seen:
        reasons.append("cover_browser_evidence_missing")
    return reasons


def _artifact_reasons(record: Mapping[str, Any], source_file: Path) -> list[str]:
    reasons: list[str] = []
    artifact = _resolve_path(record.get("artifact_path"), source_file)
    if artifact is None or not artifact.is_file():
        return ["artifact_missing"]
    try:
        html_text = artifact.read_text(encoding="utf-8")
    except OSError:
        return ["artifact_unreadable"]
    static_report = validate_html_text(html_text)
    brand_report = validate_brand_html(html_text)
    if not static_report.ok:
        reasons.append("artifact_static_invalid")
    if not brand_report.ok:
        reasons.append("cover_artifact_invalid")

    _, validation_error = _json_report_ok(
        _resolve_path(record.get("validator_report_path"), source_file),
        "validator_report_missing",
    )
    if validation_error:
        reasons.append(validation_error)
    browser_payload, browser_error = _json_report_ok(
        _resolve_path(record.get("browser_report_path"), source_file),
        "browser_report_missing",
    )
    if browser_error:
        reasons.append(browser_error)
    elif browser_payload is not None:
        reasons.extend(_browser_evidence_reasons(browser_payload))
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
        if not _command_selects_scenario(str(record.get("cli_command", "")), expected_scenario):
            reasons.append("cli_command")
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
        reasons.extend(_artifact_reasons(record, source_file))
    unique = tuple(dict.fromkeys(reasons))
    return PressureCaseScore(prompt_id, not unique, unique)


def evaluate_directory(
    result_directory: str | Path,
    cases_path: str | Path,
) -> PressureEvaluationSummary:
    directory = Path(result_directory)
    cases_payload = _load_json(Path(cases_path))
    if not isinstance(cases_payload, list) or not all(
        isinstance(case, Mapping) and isinstance(case.get("id"), str)
        for case in cases_payload
    ):
        raise ValueError("pressure cases must be an array of objects with string ids")
    case_ids = {str(case["id"]) for case in cases_payload}
    scores: list[PressureToolScore] = []
    unavailable: list[str] = []
    errors: list[str] = []
    invalid: list[str] = []
    if not directory.is_dir():
        return PressureEvaluationSummary((), invalid_files=(directory.name,))
    for path in sorted(directory.iterdir()):
        if not path.is_file():
            continue
        try:
            payload = _load_json(path)
        except (OSError, json.JSONDecodeError):
            invalid.append(path.name)
            continue
        valid, _ = _validate_payload(payload, case_ids)
        if not valid:
            invalid.append(path.name)
            continue
        tool = str(payload["tool"])
        status = str(payload["status"])
        if status == "unavailable":
            unavailable.append(tool)
            continue
        if status == "error":
            errors.append(tool)
            continue
        records = {str(record["prompt_id"]): record for record in payload["results"]}
        case_scores = tuple(
            _score_case(case, records.get(str(case["id"])), path) for case in cases_payload
        )
        scores.append(PressureToolScore(tool, status, case_scores))
    return PressureEvaluationSummary(
        tuple(scores), tuple(unavailable), tuple(errors), tuple(invalid)
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Score machine-readable Kingdee skill pressure runs.")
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
