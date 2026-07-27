from pathlib import Path

from kingdee_slide import pipeline
from kingdee_slide.validation.issues import ValidationReport


def test_pipeline_final_publish_reopens_html_with_destination_package_root(
    tmp_path: Path,
    monkeypatch,
):
    output = tmp_path / "published" / "deck.html"
    output.parent.mkdir()
    stage_root = tmp_path / "stage"
    stage_root.mkdir()
    stage_html = stage_root / "deck.html"
    reopened = (
        '<body data-kingdee-artifact="structured">'
        "reopened-final-html</body>"
    )
    stage_html.write_text(reopened, encoding="utf-8")
    calls: list[tuple[str, Path | None]] = []

    def validate_reopened(
        html_text: str,
        expected_deck=None,
        *,
        package_root: Path | None = None,
    ) -> ValidationReport:
        calls.append((html_text, package_root))
        return ValidationReport()

    monkeypatch.setattr(pipeline, "validate_html_text", validate_reopened)
    monkeypatch.setattr(
        pipeline,
        "validate_media_package",
        lambda _path, _html: ValidationReport(),
    )

    report = pipeline._publish_staged_package(
        output,
        stage_html,
        stage_root,
        "stale-in-memory-html",
        None,
    )

    assert report.ok
    assert calls == [(reopened, output.parent)]


def test_pipeline_rejects_structured_marker_removal_with_contract_residue(
    tmp_path: Path,
    monkeypatch,
):
    output = tmp_path / "published" / "deck.html"
    output.parent.mkdir()
    stage_root = tmp_path / "stage"
    stage_root.mkdir()
    stage_html = stage_root / "deck.html"
    stage_html.write_text(
        '<html><body><script id="kingdee-doc" '
        'type="application/json">{}</script></body></html>',
        encoding="utf-8",
    )
    monkeypatch.setattr(
        pipeline,
        "validate_media_package",
        lambda _path, _html: ValidationReport(),
    )

    report = pipeline._publish_staged_package(
        output,
        stage_html,
        stage_root,
        '<body data-kingdee-artifact="structured"></body>',
        None,
    )

    assert not report.ok
    assert not output.exists()
