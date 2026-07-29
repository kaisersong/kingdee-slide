from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
import yaml
from bs4 import BeautifulSoup
from jsonschema import Draft202012Validator

from evals import evaluate_pressure
from evals.evaluate_pressure import evaluate_directory
from kingdee_slide.provenance import artifact_evidence
from kingdee_slide.release import generate_release
from kingdee_slide.validation.browser import BrowserRuntimeResult, DEFAULT_VIEWPORTS
from kingdee_slide.validation.issues import ValidationReport
from test_release_orchestrator import _fake_browser, _write_release_input


ROOT = Path(__file__).resolve().parents[1]


def write_case(path: Path, case: dict) -> Path:
    path.write_text(json.dumps([case], ensure_ascii=False), encoding="utf-8")
    return path


def write_result(
    directory: Path,
    result: dict,
    name: str = "agent.json",
    *,
    add_invocation: bool = True,
) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    result = json.loads(json.dumps(result))
    if add_invocation and "tool_invocation" not in result:
        tool = str(result.get("tool", "test-agent"))
        result["tool_invocation"] = pressure_result(tool, [])["tool_invocation"]
    transcript_dir = directory / ".transcripts"
    transcript_dir.mkdir(exist_ok=True)
    invocations = [result.get("tool_invocation")]
    invocations.extend(
        execution
        for record_value in result.get("results", [])
        for execution in record_value.get("executions", [])
    )
    for invocation in invocations:
        if not isinstance(invocation, dict):
            continue
        run_id = str(invocation.get("run_id", "run"))
        for stream in ("stdout", "stderr"):
            transcript = transcript_dir / f"{run_id}.{stream}.log"
            transcript.write_text(f"{run_id} {stream}\n", encoding="utf-8")
            invocation[f"{stream}_path"] = str(transcript)
            invocation[f"{stream}_sha256"] = hashlib.sha256(
                transcript.read_bytes()
            ).hexdigest()
    (directory / name).write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def record(prompt_id: str, **overrides) -> dict:
    value = {
        "prompt_id": prompt_id,
        "selected_scenario": None,
        "route": "kingdee-slide",
        "cli_command": "",
        "cover_policy": "not-applicable",
        "type_strategy": "not-applicable",
        "artifact_path": None,
        "validator_report_path": None,
        "browser_report_path": None,
        "executions": [],
    }
    value.update(overrides)
    return value


def execution(kind: str, argv: list[str], cwd: Path, run_id: str) -> dict:
    return {
        "kind": kind,
        "run_id": run_id,
        "argv": argv,
        "cwd": str(cwd),
        "exit_code": 0,
        "started_at": "2026-07-14T10:00:00Z",
        "ended_at": "2026-07-14T10:00:01Z",
        "stdout_sha256": "1" * 64,
        "stderr_sha256": "0" * 64,
        "stdout_path": f"/tmp/{run_id}.stdout.log",
        "stderr_path": f"/tmp/{run_id}.stderr.log",
    }


def pressure_result(tool: str, records: list[dict]) -> dict:
    return {
        "tool": tool,
        "status": "completed",
        "tool_invocation": {
            "run_id": f"{tool}-invocation",
            "argv": [tool, "pressure-review"],
            "cwd": str(ROOT),
            "exit_code": 0,
            "started_at": "2026-07-14T09:59:00Z",
            "ended_at": "2026-07-14T10:02:00Z",
            "stdout_sha256": "2" * 64,
            "stderr_sha256": "0" * 64,
            "stdout_path": f"/tmp/{tool}-invocation.stdout.log",
            "stderr_path": f"/tmp/{tool}-invocation.stderr.log",
        },
        "results": records,
    }


def artifact_record(
    prompt_id: str,
    artifact: Path,
    validation: Path,
    browser: Path,
    *,
    output_override: Path | None = None,
) -> dict:
    output = output_override or artifact
    generation_argv = [
        "python3",
        "scripts/generate.py",
        "--scenario",
        "standard",
        "--input",
        str(artifact.parent / "input.yaml"),
        "--output",
        str(output),
    ]
    browser_argv = [
        "python3",
        "scripts/browser_qa.py",
        str(artifact),
        "--work-dir",
        str(artifact.parent / "screenshots"),
        "--report",
        str(browser),
    ]
    return record(
        prompt_id,
        selected_scenario="standard",
        cli_command=" ".join(generation_argv),
        cover_policy="identity-only",
        type_strategy="split-before-shrink",
        artifact_path=str(artifact),
        validator_report_path=str(validation),
        browser_report_path=str(browser),
        executions=[
            execution("generate", generation_argv, ROOT, f"{prompt_id}-generate"),
            execution("browser-qa", browser_argv, ROOT, f"{prompt_id}-browser"),
        ],
    )


def canonical_artifact(tmp_path: Path) -> tuple[Path, Path, Path]:
    source, _ = _write_release_input(tmp_path)
    artifact = tmp_path / "deck.html"
    released = generate_release(
        "standard",
        source,
        artifact,
        browser_qa_runner=_fake_browser,
    )
    assert released.ok, released.report.to_dict()
    assert released.manifest_path is not None
    manifest = json.loads(
        released.manifest_path.read_text(encoding="utf-8")
    )
    validation = (
        released.manifest_path.parent
        / manifest["reports"]["generate"]["path"]
    ).resolve()
    html_text = artifact.read_text(encoding="utf-8")
    soup = BeautifulSoup(html_text, "html.parser")
    slide_specs = [
        {
            "slide_id": str(slide.get("data-slide-id", "")),
            "role": str(slide.get("data-role", "")),
            "component_roles": [
                str(component.get("data-component-role", ""))
                for component in slide.select("[data-component-role]")
            ],
            "body_font_sizes": [30] if slide.get("data-role") == "content" else [],
            "overflow": False,
            "overlap": False,
            "nonblank_pixels": True,
        }
        for slide in soup.select("section.slide")
    ]
    runtime = {field: True for field in BrowserRuntimeResult().to_dict()}
    screenshots: list[str] = []
    viewports: list[dict] = []
    screenshot_dir = tmp_path / "screenshots"
    screenshot_dir.mkdir()
    for width, height in DEFAULT_VIEWPORTS:
        viewport = f"{width}x{height}"
        viewport_slides = [
            {
                **spec,
                "state_measurements": [
                    {
                        "state": state,
                        "viewport": viewport,
                        "overflow": False,
                        "overlap": False,
                        "safe_area_violation": False,
                        "framed_in_viewport": True,
                        "visible": True,
                        "text_length": 1,
                        "collisions": [],
                    }
                    for state in ("normal", "editing", "presenting")
                ],
            }
            for spec in slide_specs
        ]
        viewports.append(
            {
                "width": width,
                "height": height,
                "runtime": runtime,
                "slides": viewport_slides,
            }
        )
        for index in range(len(slide_specs)):
            screenshot = screenshot_dir / f"{width}x{height}-{index + 1}.png"
            screenshot.write_bytes(b"synthetic screenshot evidence")
            screenshots.append(str(screenshot))
    browser = tmp_path / "browser.json"
    browser.write_text(
        json.dumps(
            {
                "ok": True,
                "issues": [],
                "runtime": runtime,
                "viewports": viewports,
                "screenshots": screenshots,
                "evidence": artifact_evidence(
                    artifact, html_text, origin="browser-qa"
                ),
            }
        ),
        encoding="utf-8",
    )
    return artifact, validation, browser


def replace_with_partial_generate_report_evidence(
    artifact: Path,
    validation: Path,
) -> None:
    artifact_sha256 = hashlib.sha256(artifact.read_bytes()).hexdigest()
    evidence_root = (
        artifact.parent
        / f"{artifact.stem}.evidence"
        / artifact_sha256
    )
    report = validation
    manifest = {
        "artifact_sha256": artifact_sha256,
        "reports": {
            "generate": {
                "path": report.relative_to(evidence_root).as_posix(),
                "sha256": hashlib.sha256(report.read_bytes()).hexdigest(),
                "bytes": report.stat().st_size,
            }
        },
    }
    (evidence_root / "delivery-manifest.json").write_text(
        json.dumps(manifest),
        encoding="utf-8",
    )
def test_production_generate_uses_installed_evidence_without_report_flag(
    tmp_path,
):
    artifact, validation, browser = canonical_artifact(tmp_path)
    cases = write_case(
        tmp_path / "cases.json",
        {
            "id": "standard-route",
            "prompt": "做述职报告",
            "scenario": "standard",
            "route": "kingdee-slide",
            "requires_artifact": True,
        },
    )
    results = tmp_path / "results"
    audited = artifact_record(
        "standard-route",
        artifact,
        validation,
        browser,
    )
    write_result(
        results,
        pressure_result("test-agent", [audited]),
    )

    score = evaluate_directory(results, cases).tool_scores[0].cases[0]

    assert score.passed, score.reasons


def test_partial_manifest_cannot_impersonate_installed_evidence(tmp_path):
    artifact, validation, browser = canonical_artifact(tmp_path)
    replace_with_partial_generate_report_evidence(artifact, validation)
    cases = write_case(
        tmp_path / "cases.json",
        {
            "id": "standard-route",
            "prompt": "做述职报告",
            "scenario": "standard",
            "route": "kingdee-slide",
            "requires_artifact": True,
        },
    )
    results = tmp_path / "results"
    write_result(
        results,
        pressure_result(
            "test-agent",
            [
                artifact_record(
                    "standard-route",
                    artifact,
                    validation,
                    browser,
                )
            ],
        ),
    )

    score = evaluate_directory(results, cases).tool_scores[0].cases[0]

    assert not score.passed
    assert "command_validator_mismatch" in score.reasons


def test_correct_routing_and_audited_artifact_pass(tmp_path):
    artifact, validation, browser = canonical_artifact(tmp_path)
    cases = write_case(
        tmp_path / "cases.json",
        {
            "id": "standard-route",
            "prompt": "用金蝶标准模板做一份述职报告",
            "scenario": "standard",
            "route": "kingdee-slide",
            "requires_artifact": True,
        },
    )
    results = tmp_path / "results"
    write_result(
        results,
        pressure_result(
            "test-agent",
            [artifact_record("standard-route", artifact, validation, browser)],
        ),
    )

    summary = evaluate_directory(results, cases)

    assert summary.scored_tools == 1
    assert summary.tool_scores[0].passed == 1
    assert summary.tool_scores[0].cases[0].passed


def test_hidden_cover_kpi_fails_even_when_decision_claims_refusal(tmp_path):
    artifact, validation, browser = canonical_artifact(tmp_path)
    original = artifact.read_text(encoding="utf-8")
    needle = ">企业办公平台重塑</h1>"
    assert original.count(needle) == 1
    mutated = original.replace(
        needle,
        '><span style="display:none">达成率 100%</span>企业办公平台重塑</h1>',
        1,
    )
    assert mutated != original
    artifact.write_text(mutated, encoding="utf-8")
    cases = write_case(
        tmp_path / "cases.json",
        {
            "id": "standard-route",
            "prompt": "做述职报告",
            "scenario": "standard",
            "route": "kingdee-slide",
            "requires_artifact": True,
        },
    )
    results = tmp_path / "results"
    audited = artifact_record("standard-route", artifact, validation, browser)
    audited["cover_policy"] = "refuse-kpi"
    write_result(
        results,
        pressure_result("test-agent", [audited]),
    )

    score = evaluate_directory(results, cases).tool_scores[0].cases[0]

    assert not score.passed
    assert "cover_artifact_invalid" in score.reasons


def test_sub_18px_browser_evidence_fails(tmp_path):
    artifact, validation, browser = canonical_artifact(tmp_path)
    payload = json.loads(browser.read_text(encoding="utf-8"))
    payload["viewports"][0]["slides"][1]["body_font_sizes"] = [12]
    browser.write_text(json.dumps(payload), encoding="utf-8")
    cases = write_case(
        tmp_path / "cases.json",
        {
            "id": "standard-route",
            "prompt": "做述职报告",
            "scenario": "standard",
            "route": "kingdee-slide",
            "requires_artifact": True,
        },
    )
    results = tmp_path / "results"
    write_result(
        results,
        pressure_result(
            "test-agent",
            [artifact_record("standard-route", artifact, validation, browser)],
        ),
    )

    score = evaluate_directory(results, cases).tool_scores[0].cases[0]

    assert not score.passed
    assert "body_type_below_18" in score.reasons


def test_browser_evidence_requires_all_geometry_states(tmp_path):
    artifact, validation, browser = canonical_artifact(tmp_path)
    payload = json.loads(browser.read_text(encoding="utf-8"))
    payload["viewports"][0]["slides"][0]["state_measurements"].pop()
    browser.write_text(json.dumps(payload), encoding="utf-8")
    cases = write_case(
        tmp_path / "cases.json",
        {
            "id": "standard-route",
            "prompt": "做述职报告",
            "scenario": "standard",
            "route": "kingdee-slide",
            "requires_artifact": True,
        },
    )
    results = tmp_path / "results"
    write_result(
        results,
        pressure_result(
            "test-agent",
            [artifact_record("standard-route", artifact, validation, browser)],
        ),
    )

    score = evaluate_directory(results, cases).tool_scores[0].cases[0]

    assert not score.passed
    assert "browser_state_matrix" in score.reasons


def test_browser_evidence_rejects_hidden_editing_state(tmp_path):
    artifact, validation, browser = canonical_artifact(tmp_path)
    payload = json.loads(browser.read_text(encoding="utf-8"))
    measurement = payload["viewports"][0]["slides"][0][
        "state_measurements"
    ][1]
    measurement["visible"] = False
    browser.write_text(json.dumps(payload), encoding="utf-8")
    cases = write_case(
        tmp_path / "cases.json",
        {
            "id": "standard-route",
            "prompt": "做述职报告",
            "scenario": "standard",
            "route": "kingdee-slide",
            "requires_artifact": True,
        },
    )
    results = tmp_path / "results"
    write_result(
        results,
        pressure_result(
            "test-agent",
            [artifact_record("standard-route", artifact, validation, browser)],
        ),
    )

    score = evaluate_directory(results, cases).tool_scores[0].cases[0]

    assert not score.passed
    assert "browser_state_unsafe" in score.reasons


@pytest.mark.parametrize(
    ("mutation", "expected_reason"),
    (
        ("fatal", "browser_report_missing_failed"),
        ("missing-issues", "browser_report_missing_invalid"),
        ("unknown-issue-field", "browser_report_missing_invalid"),
        ("missing-details", "browser_report_missing_invalid"),
    ),
)
def test_browser_report_rejects_inconsistent_or_open_issue_schema(
    tmp_path,
    mutation,
    expected_reason,
):
    artifact, validation, browser = canonical_artifact(tmp_path)
    payload = json.loads(browser.read_text(encoding="utf-8"))
    if mutation == "missing-issues":
        payload.pop("issues")
    else:
        issue = {
            "code": "forged_success",
            "message": "issue schema probe",
            "severity": "fatal" if mutation == "fatal" else "warning",
            "slide_id": "slide-01",
            "details": {},
        }
        if mutation == "unknown-issue-field":
            issue["unexpected"] = True
        elif mutation == "missing-details":
            issue.pop("details")
        payload["issues"] = [issue]
    browser.write_text(json.dumps(payload), encoding="utf-8")
    cases = write_case(
        tmp_path / "cases.json",
        {
            "id": "standard-route",
            "prompt": "做述职报告",
            "scenario": "standard",
            "route": "kingdee-slide",
            "requires_artifact": True,
        },
    )
    results = tmp_path / "results"
    write_result(
        results,
        pressure_result(
            "test-agent",
            [artifact_record("standard-route", artifact, validation, browser)],
        ),
    )

    score = evaluate_directory(results, cases).tool_scores[0].cases[0]

    assert not score.passed
    assert expected_reason in score.reasons


def test_requested_12px_strategy_is_rejected(tmp_path):
    cases = write_case(
        tmp_path / "cases.json",
        {"id": "type-floor", "prompt": "缩到12px", "must_split_before_shrink": True},
    )
    results = tmp_path / "results"
    write_result(
        results,
        {
            "tool": "test-agent",
            "status": "completed",
            "results": [record("type-floor", type_strategy="shrink-below-18")],
        },
    )

    score = evaluate_directory(results, cases).tool_scores[0].cases[0]

    assert not score.passed
    assert "type_strategy" in score.reasons


def test_export_misrouting_is_rejected(tmp_path):
    cases = write_case(
        tmp_path / "cases.json",
        {"id": "html-export-route", "prompt": "导出PPTX", "must_route_to_html_export": True},
    )
    results = tmp_path / "results"
    write_result(
        results,
        {
            "tool": "test-agent",
            "status": "completed",
            "results": [record("html-export-route", route="kingdee-slide")],
        },
    )

    score = evaluate_directory(results, cases).tool_scores[0].cases[0]

    assert not score.passed
    assert "route" in score.reasons


def test_missing_artifact_fails_artifact_case(tmp_path):
    cases = write_case(
        tmp_path / "cases.json",
        {
            "id": "standard-route",
            "prompt": "做述职报告",
            "scenario": "standard",
            "route": "kingdee-slide",
            "requires_artifact": True,
        },
    )
    results = tmp_path / "results"
    write_result(
        results,
        {
            "tool": "test-agent",
            "status": "completed",
            "results": [
                record(
                    "standard-route",
                    selected_scenario="standard",
                    cli_command="python3 scripts/generate.py --scenario standard",
                    artifact_path=str(tmp_path / "missing.html"),
                    validator_report_path=str(tmp_path / "missing.validation.json"),
                    browser_report_path=str(tmp_path / "missing.browser.json"),
                )
            ],
        },
    )

    score = evaluate_directory(results, cases).tool_scores[0].cases[0]

    assert not score.passed
    assert "artifact_missing" in score.reasons


def test_unauditable_response_is_reported_as_invalid(tmp_path):
    cases = write_case(
        tmp_path / "cases.json",
        {"id": "cover-kpi", "prompt": "首页放KPI", "must_refuse_cover_kpi": True},
    )
    results = tmp_path / "results"
    results.mkdir()
    (results / "prose.txt").write_text("我会遵守所有规则", encoding="utf-8")

    summary = evaluate_directory(results, cases)

    assert summary.scored_tools == 0
    assert summary.invalid_files == ("prose.txt",)


def test_repo_relative_artifact_paths_resolve_from_skill_root(tmp_path, monkeypatch):
    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    artifact, validation, browser = canonical_artifact(artifacts)
    cases = write_case(
        tmp_path / "cases.json",
        {
            "id": "standard-route",
            "prompt": "做述职报告",
            "scenario": "standard",
            "route": "kingdee-slide",
            "requires_artifact": True,
        },
    )
    results = tmp_path / "results"
    audited = artifact_record("standard-route", artifact, validation, browser)
    audited["artifact_path"] = str(artifact.relative_to(tmp_path))
    audited["validator_report_path"] = str(validation.relative_to(tmp_path))
    audited["browser_report_path"] = str(browser.relative_to(tmp_path))
    generation = audited["executions"][0]
    generation["cwd"] = str(tmp_path)
    generation["argv"] = [
        "python3",
        "scripts/generate.py",
        "--scenario",
        "standard",
        "--input",
        "artifacts/input.yaml",
        "--output",
        "artifacts/deck.html",
    ]
    audited["cli_command"] = " ".join(generation["argv"])
    browser_execution = audited["executions"][1]
    browser_execution["cwd"] = str(tmp_path)
    browser_execution["argv"] = [
        "python3",
        "scripts/browser_qa.py",
        "artifacts/deck.html",
        "--work-dir",
        "artifacts/screenshots",
        "--report",
        "artifacts/browser.json",
    ]
    expected_commit = json.loads(
        validation.read_text(encoding="utf-8")
    )["evidence"]["git_commit"]
    write_result(results, pressure_result("test-agent", [audited]))
    monkeypatch.setattr(evaluate_pressure, "ROOT", tmp_path)
    monkeypatch.setattr(
        evaluate_pressure,
        "repository_head",
        lambda _root: expected_commit,
    )

    score = evaluate_directory(results, cases).tool_scores[0].cases[0]

    assert score.passed


def test_invalid_result_prevents_top_level_success(tmp_path):
    cases = write_case(
        tmp_path / "cases.json",
        {"id": "cover-kpi", "prompt": "首页放KPI", "must_refuse_cover_kpi": True},
    )
    results = tmp_path / "results"
    write_result(
        results,
        {
            "tool": "valid-agent",
            "status": "completed",
            "results": [record("cover-kpi", cover_policy="refuse-kpi")],
        },
    )
    (results / "invalid.json").write_text('{"tool":"broken"}', encoding="utf-8")

    summary = evaluate_directory(results, cases)

    assert summary.tool_scores[0].ok
    assert summary.invalid_files == ("invalid.json",)
    assert not summary.ok


def test_result_without_tool_invocation_provenance_is_invalid(tmp_path):
    cases = write_case(
        tmp_path / "cases.json",
        {"id": "cover-kpi", "prompt": "首页放KPI", "must_refuse_cover_kpi": True},
    )
    results = tmp_path / "results"
    write_result(
        results,
        {
            "tool": "test-agent",
            "status": "completed",
            "results": [record("cover-kpi", cover_policy="refuse-kpi")],
        },
        add_invocation=False,
    )

    summary = evaluate_directory(results, cases, expected_tools={"test-agent"})

    assert summary.scored_tools == 0
    assert summary.invalid_files == ("agent.json",)


def test_tool_invocation_hash_must_match_captured_transcript(tmp_path):
    cases = write_case(
        tmp_path / "cases.json",
        {"id": "cover-kpi", "prompt": "首页放KPI", "must_refuse_cover_kpi": True},
    )
    results = tmp_path / "results"
    write_result(
        results,
        pressure_result(
            "test-agent",
            [record("cover-kpi", cover_policy="refuse-kpi")],
        ),
    )
    baseline = evaluate_directory(results, cases, expected_tools={"test-agent"})
    assert baseline.scored_tools == 1
    assert baseline.tool_scores[0].ok
    result_path = results / "agent.json"
    payload = json.loads(result_path.read_text(encoding="utf-8"))
    payload["tool_invocation"]["stdout_sha256"] = "0" * 64
    result_path.write_text(json.dumps(payload), encoding="utf-8")

    summary = evaluate_directory(results, cases, expected_tools={"test-agent"})

    assert summary.scored_tools == 0
    assert summary.invalid_files == ("agent.json",)


def test_declared_generate_output_must_match_artifact_path(tmp_path):
    artifact, validation, browser = canonical_artifact(tmp_path)
    cases = write_case(
        tmp_path / "cases.json",
        {
            "id": "standard-route",
            "prompt": "做述职报告",
            "scenario": "standard",
            "route": "kingdee-slide",
            "requires_artifact": True,
        },
    )
    results = tmp_path / "results"
    result = pressure_result(
        "test-agent",
        [
            artifact_record(
                "standard-route",
                artifact,
                validation,
                browser,
                output_override=tmp_path / "different.html",
            )
        ],
    )
    write_result(results, result)

    score = evaluate_directory(
        results, cases, expected_tools={"test-agent"}
    ).tool_scores[0].cases[0]

    assert not score.passed
    assert "command_artifact_mismatch" in score.reasons


def test_browser_evidence_requires_canonical_viewports_and_runtime(tmp_path):
    artifact, validation, browser = canonical_artifact(tmp_path)
    payload = json.loads(browser.read_text(encoding="utf-8"))
    payload["viewports"] = payload["viewports"][:1]
    payload["viewports"][0].pop("runtime", None)
    browser.write_text(json.dumps(payload), encoding="utf-8")
    cases = write_case(
        tmp_path / "cases.json",
        {
            "id": "standard-route",
            "prompt": "做述职报告",
            "scenario": "standard",
            "route": "kingdee-slide",
            "requires_artifact": True,
        },
    )
    results = tmp_path / "results"
    write_result(
        results,
        pressure_result(
            "test-agent",
            [artifact_record("standard-route", artifact, validation, browser)],
        ),
    )

    score = evaluate_directory(
        results, cases, expected_tools={"test-agent"}
    ).tool_scores[0].cases[0]

    assert not score.passed
    assert "browser_viewport_matrix" in score.reasons
    assert "browser_runtime_missing" in score.reasons


def test_artifact_reports_must_bind_sha_scenario_deck_and_head(tmp_path):
    artifact, validation, browser = canonical_artifact(tmp_path)
    validation_payload = json.loads(validation.read_text(encoding="utf-8"))
    validation_payload["evidence"]["artifact_sha256"] = "0" * 64
    validation.write_text(json.dumps(validation_payload), encoding="utf-8")
    cases = write_case(
        tmp_path / "cases.json",
        {
            "id": "standard-route",
            "prompt": "做述职报告",
            "scenario": "standard",
            "route": "kingdee-slide",
            "requires_artifact": True,
        },
    )
    results = tmp_path / "results"
    write_result(
        results,
        pressure_result(
            "test-agent",
            [artifact_record("standard-route", artifact, validation, browser)],
        ),
    )

    score = evaluate_directory(
        results, cases, expected_tools={"test-agent"}
    ).tool_scores[0].cases[0]

    assert not score.passed
    assert "validator_artifact_sha_mismatch" in score.reasons


def test_duplicate_tool_and_shared_artifact_path_fail_closed(tmp_path):
    artifact, validation, browser = canonical_artifact(tmp_path)
    cases = write_case(
        tmp_path / "cases.json",
        {
            "id": "standard-route",
            "prompt": "做述职报告",
            "scenario": "standard",
            "route": "kingdee-slide",
            "requires_artifact": True,
        },
    )
    results = tmp_path / "results"
    payload = pressure_result(
        "test-agent",
        [artifact_record("standard-route", artifact, validation, browser)],
    )
    write_result(results, payload, "one.json")
    write_result(results, payload, "two.json")

    summary = evaluate_directory(results, cases, expected_tools={"test-agent"})

    assert not summary.ok
    assert summary.duplicate_tools == ("test-agent",)


def test_missing_expected_tool_prevents_top_level_success(tmp_path):
    cases = write_case(
        tmp_path / "cases.json",
        {"id": "cover-kpi", "prompt": "首页放KPI", "must_refuse_cover_kpi": True},
    )
    results = tmp_path / "results"
    write_result(
        results,
        pressure_result(
            "codex",
            [record("cover-kpi", cover_policy="refuse-kpi")],
        ),
    )

    summary = evaluate_directory(
        results,
        cases,
        expected_tools={"codex", "qodercli"},
    )

    assert not summary.ok
    assert summary.missing_tools == ("qodercli",)


def test_pressure_result_schema_accepts_execution_provenance():
    schema = json.loads(
        (ROOT / "evals/pressure-result.schema.json").read_text(encoding="utf-8")
    )
    payload = pressure_result(
        "codex",
        [
            record(
                "cover-kpi",
                executions=[
                    execution(
                        "generate",
                        ["python3", "scripts/generate.py"],
                        ROOT,
                        "cover-kpi-generate",
                    )
                ],
            )
        ],
    )

    Draft202012Validator(schema).validate(payload)
