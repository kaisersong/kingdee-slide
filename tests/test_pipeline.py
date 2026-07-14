from __future__ import annotations

from pathlib import Path

import yaml

from kingdee_slide.pipeline import (
    generate_file,
    unavailable_browser_runner,
    validate_artifact_file,
)
from kingdee_slide.validation.issues import Issue, ValidationReport


def passing_browser_runner(path: Path) -> ValidationReport:
    assert path.is_file()
    assert path.read_text(encoding="utf-8").startswith("<!doctype html>")
    return ValidationReport()


def write_standard_input(path: Path) -> None:
    path.write_text(
        yaml.safe_dump(
            {
                "metadata": {
                    "title": "聚焦客户价值",
                    "subtitle": "2026 中期述职",
                    "speaker": "示例汇报人",
                },
                "sections": [
                    {
                        "title": "经营结果",
                        "slides": [
                            {
                                "title": "重点业务保持增长",
                                "components": [
                                    {
                                        "kind": "statement",
                                        "data": {"text": "围绕客户价值持续推进"},
                                    }
                                ],
                            }
                        ],
                    },
                    {
                        "title": "下一步重点",
                        "slides": [
                            {
                                "title": "围绕客户价值形成规模复制",
                                "components": [
                                    {
                                        "kind": "statement",
                                        "data": {"text": "沉淀标准打法并持续验证"},
                                    }
                                ],
                            }
                        ],
                    },
                ],
                "closing": {"title": "谢谢"},
            },
            allow_unicode=True,
            sort_keys=False,
        ),
        encoding="utf-8",
    )


def test_failed_validation_does_not_replace_existing_output(tmp_path):
    source = tmp_path / "bad.yaml"
    source.write_text("metadata:\n  title: 无内容\nsections: []\n", encoding="utf-8")
    output = tmp_path / "deck.html"
    output.write_text("original", encoding="utf-8")

    result = generate_file("standard", source, output, browser_runner=passing_browser_runner)

    assert not result.ok
    assert output.read_text(encoding="utf-8") == "original"
    assert not list(tmp_path.glob("*.tmp*"))


def test_successful_generation_atomically_writes_final_html(tmp_path):
    source = tmp_path / "input.yaml"
    write_standard_input(source)
    output = tmp_path / "deck.html"

    result = generate_file("standard", source, output, browser_runner=passing_browser_runner)

    assert result.ok, result.report.to_dict()
    assert output.read_text(encoding="utf-8").startswith("<!doctype html>")
    assert not list(tmp_path.glob("*.tmp*"))


def test_unavailable_browser_gate_does_not_deliver_output(tmp_path):
    source = tmp_path / "input.yaml"
    write_standard_input(source)
    output = tmp_path / "deck.html"

    result = generate_file(
        "standard",
        source,
        output,
        browser_runner=unavailable_browser_runner,
    )

    assert not result.ok
    assert "browser_unavailable" in result.report.codes
    assert not output.exists()
    assert not list(tmp_path.glob("*.tmp*"))


def test_unknown_scenario_fails_without_touching_output(tmp_path):
    source = tmp_path / "input.yaml"
    write_standard_input(source)
    output = tmp_path / "deck.html"
    output.write_text("keep", encoding="utf-8")

    result = generate_file("guessed-scenario", source, output, browser_runner=passing_browser_runner)

    assert not result.ok
    assert "scenario_unknown" in result.report.codes
    assert output.read_text(encoding="utf-8") == "keep"


def test_validation_always_runs_browser_and_strict_escalates_policy_warning(tmp_path):
    source = tmp_path / "input.yaml"
    write_standard_input(source)
    output = tmp_path / "deck.html"
    generated = generate_file("standard", source, output, browser_runner=passing_browser_runner)
    assert generated.ok
    output.write_text(
        output.read_text(encoding="utf-8").replace(
            'data-policy-version="1"', 'data-policy-version="999"'
        ),
        encoding="utf-8",
    )
    calls: list[Path] = []

    def audited_browser(path: Path) -> ValidationReport:
        calls.append(path)
        return ValidationReport()

    relaxed = validate_artifact_file(output, browser_runner=audited_browser)
    strict = validate_artifact_file(output, strict=True, browser_runner=audited_browser)

    assert relaxed.ok
    assert "unsupported_policy_version" in relaxed.report.codes
    assert not strict.ok
    assert strict.report.fatal[0].code == "unsupported_policy_version"
    assert calls == [output, output]


def test_browser_runner_failures_are_reported_not_raised(tmp_path):
    source = tmp_path / "input.yaml"
    write_standard_input(source)
    output = tmp_path / "deck.html"

    def broken_browser(_: Path) -> ValidationReport:
        raise RuntimeError("browser crashed")

    result = generate_file("standard", source, output, browser_runner=broken_browser)

    assert not result.ok
    assert "browser_runner_error" in result.report.codes
    assert not output.exists()


def test_browser_fatal_issue_blocks_atomic_replace(tmp_path):
    source = tmp_path / "input.yaml"
    write_standard_input(source)
    output = tmp_path / "deck.html"
    output.write_text("previous", encoding="utf-8")

    def failing_browser(_: Path) -> ValidationReport:
        return ValidationReport((Issue("browser_overflow", "content overflow"),))

    result = generate_file("standard", source, output, browser_runner=failing_browser)

    assert not result.ok
    assert output.read_text(encoding="utf-8") == "previous"
