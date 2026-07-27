from __future__ import annotations

import importlib.util
from pathlib import Path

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
        ],
        browser_runner=passing_browser_runner,
    )

    assert code == 0
    assert output.is_file()
    assert not (tmp_path / "legacy.evidence").exists()
