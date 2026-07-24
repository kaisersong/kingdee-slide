from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

from kingdee_slide.pipeline import generate_file
from kingdee_slide.validation.issues import ValidationReport

from test_pipeline import passing_browser_runner, write_standard_input


ROOT = Path(__file__).resolve().parents[1]


def load_script(name: str):
    path = ROOT / "scripts" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"kingdee_{name}_cli", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_generate_cli_requires_explicit_scenario(tmp_path):
    source = tmp_path / "input.yaml"
    write_standard_input(source)
    output = tmp_path / "deck.html"

    result = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts/generate.py"),
            "--input",
            str(source),
            "--output",
            str(output),
        ],
        capture_output=True,
        text=True,
    )

    assert result.returncode == 2
    assert "--scenario" in result.stderr
    assert not output.exists()


def test_generate_cli_main_returns_zero_with_audited_browser(tmp_path):
    source = tmp_path / "input.yaml"
    write_standard_input(source)
    output = tmp_path / "deck.html"
    report = tmp_path / "deck.validation.json"
    cli = load_script("generate")

    code = cli.main(
        [
            "--scenario",
            "standard",
            "--input",
            str(source),
            "--output",
            str(output),
            "--report",
            str(report),
            "--relaxed",
            "--no-evidence",
        ],
        browser_runner=passing_browser_runner,
    )

    assert code == 0
    assert output.exists()
    assert report.exists()


def test_generate_cli_production_adapter_uses_real_browser_gate(tmp_path):
    source = tmp_path / "input.yaml"
    write_standard_input(source)
    output = tmp_path / "deck.html"
    cli = load_script("generate")

    code = cli.main(
        [
            "--scenario",
            "standard",
            "--input",
            str(source),
            "--output",
            str(output),
            "--relaxed",
            "--no-evidence",
        ]
    )

    assert code == 0
    assert output.exists()


def test_validate_cli_warning_exits_zero_relaxed_and_one_strict(tmp_path):
    source = tmp_path / "input.yaml"
    write_standard_input(source)
    output = tmp_path / "deck.html"
    generated = generate_file("standard", source, output, browser_runner=passing_browser_runner)
    assert generated.ok
    output.write_text(
        output.read_text(encoding="utf-8").replace(
            'data-policy-version="1"', 'data-policy-version="future"'
        ),
        encoding="utf-8",
    )
    calls = 0

    def browser(path: Path) -> ValidationReport:
        nonlocal calls
        calls += 1
        assert path == output
        return ValidationReport()

    cli = load_script("validate")
    relaxed_report = tmp_path / "relaxed.json"
    strict_report = tmp_path / "strict.json"
    relaxed = cli.main(
        [str(output), "--report", str(relaxed_report)], browser_runner=browser
    )
    strict = cli.main(
        [str(output), "--strict", "--report", str(strict_report)],
        browser_runner=browser,
    )

    assert relaxed == 0
    assert strict == 1
    assert calls == 2
    assert relaxed_report.exists() and strict_report.exists()


def test_validate_cli_usage_errors_exit_two():
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts/validate.py")],
        capture_output=True,
        text=True,
    )

    assert result.returncode == 2
