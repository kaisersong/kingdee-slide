from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from kingdee_slide.delivery import verify_delivery_bundle

from test_pipeline import passing_browser_runner, write_standard_input
from test_release_orchestrator import _fake_browser, _write_release_input


ROOT = Path(__file__).resolve().parents[1]


def _load_generate_cli():
    path = ROOT / "scripts" / "generate.py"
    spec = importlib.util.spec_from_file_location("kingdee_generate_release_cli", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_generate_cli_defaults_to_strict_evidence_release(tmp_path: Path) -> None:
    source, _ = _write_release_input(tmp_path)
    output = tmp_path / "published" / "deck.html"
    cli = _load_generate_cli()

    code = cli.main(
        [
            "--scenario",
            "standard",
            "--input",
            str(source),
            "--output",
            str(output),
        ],
        browser_runner=_fake_browser,
    )

    assert code == 0
    assert verify_delivery_bundle(output).ok


def test_generate_cli_relaxed_no_evidence_is_explicit_compatibility_path(
    tmp_path: Path,
) -> None:
    source = tmp_path / "legacy.yaml"
    write_standard_input(source)
    output = tmp_path / "legacy.html"
    report = tmp_path / "legacy-report.json"
    cli = _load_generate_cli()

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
            "--report",
            str(report),
        ],
        browser_runner=passing_browser_runner,
    )

    assert code == 0
    assert output.is_file()
    assert report.is_file()
    assert not (tmp_path / "legacy.evidence").exists()


@pytest.mark.parametrize("strict_flags", [[], ["--strict"]], ids=["default", "strict"])
@pytest.mark.parametrize(
    "report_target",
    ["separate", "input", "output"],
)
def test_generate_cli_rejects_production_report_before_generation(
    tmp_path: Path,
    strict_flags: list[str],
    report_target: str,
) -> None:
    source, _ = _write_release_input(tmp_path)
    output = tmp_path / "published" / "deck.html"
    output.parent.mkdir(parents=True)
    output.write_bytes(b"previous-known-good-html")
    report = {
        "separate": tmp_path / "command-report.json",
        "input": source,
        "output": output,
    }[report_target]
    if report_target == "separate":
        report.write_bytes(b"previous-known-good-report")
    source_before = source.read_bytes()
    output_before = output.read_bytes()
    report_before = report.read_bytes()
    browser_calls: list[Path] = []
    cli = _load_generate_cli()

    def browser_runner(path: Path, **kwargs):
        browser_calls.append(path)
        return _fake_browser(path, **kwargs)

    with pytest.raises(SystemExit) as raised:
        cli.main(
            [
                "--scenario",
                "standard",
                "--input",
                str(source),
                "--output",
                str(output),
                *strict_flags,
                "--report",
                str(report),
            ],
            browser_runner=browser_runner,
        )

    assert raised.value.code == 2
    assert browser_calls == []
    assert source.read_bytes() == source_before
    assert output.read_bytes() == output_before
    assert report.read_bytes() == report_before


@pytest.mark.parametrize(
    "conflicting_flags",
    [
        ["--strict", "--relaxed"],
        ["--strict", "--no-evidence"],
        ["--strict", "--relaxed", "--no-evidence"],
    ],
)
def test_generate_cli_rejects_strict_relaxed_conflicts_before_generation(
    tmp_path: Path,
    conflicting_flags: list[str],
) -> None:
    source, _ = _write_release_input(tmp_path)
    output = tmp_path / "deck.html"
    cli = _load_generate_cli()

    with pytest.raises(SystemExit) as raised:
        cli.main(
            [
                "--scenario",
                "standard",
                "--input",
                str(source),
                "--output",
                str(output),
                *conflicting_flags,
            ],
            browser_runner=passing_browser_runner,
        )

    assert raised.value.code == 2
    assert not output.exists()
