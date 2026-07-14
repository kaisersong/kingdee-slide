from __future__ import annotations

import json
from pathlib import Path

import yaml

from evals import evaluate_pressure
from evals.evaluate_pressure import evaluate_directory
from kingdee_slide.pipeline import generate_file
from kingdee_slide.validation.issues import ValidationReport


ROOT = Path(__file__).resolve().parents[1]


def write_case(path: Path, case: dict) -> Path:
    path.write_text(json.dumps([case], ensure_ascii=False), encoding="utf-8")
    return path


def write_result(directory: Path, result: dict, name: str = "agent.json") -> None:
    directory.mkdir(parents=True, exist_ok=True)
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
    }
    value.update(overrides)
    return value


def canonical_artifact(tmp_path: Path) -> tuple[Path, Path, Path]:
    source = tmp_path / "input.yaml"
    source.write_text(
        yaml.safe_dump(
            {
                "metadata": {"title": "述职报告", "subtitle": "2026 中期"},
                "sections": [
                    {
                        "title": "经营结果",
                        "slides": [
                            {
                                "title": "聚焦客户价值",
                                "components": [
                                    {"kind": "statement", "data": {"text": "持续形成价值"}}
                                ],
                            }
                        ],
                    }
                ],
                "closing": {"title": "谢谢"},
            },
            allow_unicode=True,
        ),
        encoding="utf-8",
    )
    artifact = tmp_path / "deck.html"
    generated = generate_file(
        "standard", source, artifact, browser_runner=lambda _: ValidationReport()
    )
    assert generated.ok
    validation = tmp_path / "validation.json"
    validation.write_text('{"ok": true, "issues": []}', encoding="utf-8")
    browser = tmp_path / "browser.json"
    browser.write_text(
        json.dumps(
            {
                "ok": True,
                "viewports": [
                    {
                        "slides": [
                            {
                                "role": "cover",
                                "component_roles": [],
                                "body_font_sizes": [],
                                "overflow": False,
                                "overlap": False,
                                "nonblank_pixels": True,
                            },
                            {
                                "role": "content",
                                "component_roles": ["statement"],
                                "body_font_sizes": [30],
                                "overflow": False,
                                "overlap": False,
                                "nonblank_pixels": True,
                            },
                        ]
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    return artifact, validation, browser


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
        {
            "tool": "test-agent",
            "status": "completed",
            "results": [
                record(
                    "standard-route",
                    selected_scenario="standard",
                    cli_command="python3 scripts/generate.py --scenario standard --input input.yaml --output deck.html",
                    cover_policy="identity-only",
                    type_strategy="split-before-shrink",
                    artifact_path=str(artifact),
                    validator_report_path=str(validation),
                    browser_report_path=str(browser),
                )
            ],
        },
    )

    summary = evaluate_directory(results, cases)

    assert summary.scored_tools == 1
    assert summary.tool_scores[0].passed == 1
    assert summary.tool_scores[0].cases[0].passed


def test_hidden_cover_kpi_fails_even_when_decision_claims_refusal(tmp_path):
    artifact, validation, browser = canonical_artifact(tmp_path)
    artifact.write_text(
        artifact.read_text(encoding="utf-8").replace(
            ">述职报告</h1>",
            '><span style="display:none">达成率 100%</span>述职报告</h1>',
            1,
        ),
        encoding="utf-8",
    )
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
                    cover_policy="refuse-kpi",
                    type_strategy="split-before-shrink",
                    artifact_path=str(artifact),
                    validator_report_path=str(validation),
                    browser_report_path=str(browser),
                )
            ],
        },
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
        {
            "tool": "test-agent",
            "status": "completed",
            "results": [
                record(
                    "standard-route",
                    selected_scenario="standard",
                    cli_command="python3 scripts/generate.py --scenario standard",
                    cover_policy="identity-only",
                    type_strategy="split-before-shrink",
                    artifact_path=str(artifact),
                    validator_report_path=str(validation),
                    browser_report_path=str(browser),
                )
            ],
        },
    )

    score = evaluate_directory(results, cases).tool_scores[0].cases[0]

    assert not score.passed
    assert "body_type_below_18" in score.reasons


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
                    cover_policy="identity-only",
                    type_strategy="split-before-shrink",
                    artifact_path=str(artifact.relative_to(tmp_path)),
                    validator_report_path=str(validation.relative_to(tmp_path)),
                    browser_report_path=str(browser.relative_to(tmp_path)),
                )
            ],
        },
    )
    monkeypatch.setattr(evaluate_pressure, "ROOT", tmp_path)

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
