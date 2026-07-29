from __future__ import annotations

import hashlib
import importlib
import json
import os
import subprocess
import sys
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

import pytest
import yaml
from bs4 import BeautifulSoup

from kingdee_slide.errors import ContractError
from kingdee_slide.ir import KingdeeDeck, Slide
from kingdee_slide.renderer import html as renderer_html
from kingdee_slide.scenarios.meeting_report import (
    MEETING_REPORT_SCENARIO,
    normalize_meeting,
    plan_meeting,
)
from kingdee_slide.scenarios.standard import (
    STANDARD_SCENARIO,
    build_deck as build_standard,
    normalize_standard,
    plan_standard,
)
from kingdee_slide.scenarios.standard.policy import SOURCE_ISSUE_CODES
from kingdee_slide.validation.ir import validate_deck_or_raise


NOW = datetime(2026, 7, 27, 12, 34, 56, tzinfo=timezone.utc)
ROOT = Path(__file__).resolve().parents[2]
HEX_A = "a" * 64
HEX_B = "b" * 64
CLASSIFICATIONS = (
    "01-top-secret",
    "02-confidential",
    "03-secret",
    "04-internal",
    "public",
)


def _migration_api():
    try:
        module = importlib.import_module("scripts.migrate_legacy_html")
    except ModuleNotFoundError:
        pytest.fail("legacy classifier/migrator API does not exist")
    return (
        module.classify_legacy_html,
        module.migrate_legacy_file,
        module.migrate_legacy_html_text,
    )


def classify_legacy_html(html: str) -> str:
    classify, _, _ = _migration_api()
    return classify(html)


def migrate_legacy_file(*args, **kwargs):
    _, migrate_file, _ = _migration_api()
    return migrate_file(*args, **kwargs)


def migrate_legacy_html_text(*args, **kwargs):
    _, _, migrate_text = _migration_api()
    return migrate_text(*args, **kwargs)


def _legacy_html(
    *,
    scenario: str = "standard",
    profile: str = "kingdee-standard-v1",
    v1: bool = False,
    editor_state: str | None = None,
    source_status: str | None = None,
    coverage: str = "complete",
    assurance: str = "primary-source-verified",
    deck_hash: str | None = HEX_A,
    structure_hash: str | None = HEX_B,
    body_extra: str = "",
    cover: str | None = None,
    closing: str | None = None,
) -> str:
    if source_status is None:
        source_status = "verified" if v1 else (
            "complete" if scenario == "standard" else "verified"
        )
    attrs = {
        "data-preset": "Kingdee",
        "data-scenario": scenario,
        "data-deck-id": "legacy-deck",
        "data-policy-version": "1",
        "data-brand-contract": profile,
        "data-classification": "04-internal",
        "data-source-trace-status": source_status,
        "data-source-trace-coverage": coverage,
        "data-source-fact-assurance": assurance,
    }
    if v1:
        attrs["data-kingdee-artifact"] = "legacy"
        attrs["data-kingdee-artifact-version"] = "1"
    if editor_state is not None:
        attrs["data-editor-state"] = editor_state
    if deck_hash is not None:
        attrs["data-deck-sha256"] = deck_hash
    if structure_hash is not None:
        attrs["data-structure-sha256"] = structure_hash
    rendered_attrs = " ".join(f'{key}="{value}"' for key, value in attrs.items())
    cover_html = cover or (
        '<section class="slide cover" data-role="cover" '
        'data-slide-title="年度汇报" data-notes="">'
        '<h1 data-cover-field="title">年度汇报</h1>'
        '<span data-cover-field="classification">④ 内部公开 请勿外传</span>'
        "</section>"
    )
    closing_html = closing or (
        '<section class="slide closing" data-role="closing" '
        'data-slide-title="谢谢" data-notes="">'
        '<div class="closing-content">'
        '<h2 class="closing-title">谢谢</h2>'
        '<p class="closing-subtitle"></p>'
        "</div>"
        '<img class="closing-wordmark" src="data:image/png;base64,AA==" alt="">'
        "</section>"
    )
    return (
        "<!doctype html><html><body "
        + rendered_attrs
        + body_extra
        + "><main class=\"deck-viewport\" "
        'aria-label="Kingdee presentation"><div class="deck-stage">'
        + cover_html
        + closing_html
        + "</div></main></body></html>"
    )


def test_legacy_migration_cli_help_succeeds_from_a_clean_process():
    environment = dict(os.environ)
    environment["PYTHONPATH"] = str(ROOT)
    environment["PYTHONDONTWRITEBYTECODE"] = "1"

    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts/migrate_legacy_html.py"), "--help"],
        cwd=ROOT,
        env=environment,
        text=True,
        capture_output=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert "Migrate verified Kingdee legacy HTML" in result.stdout


@pytest.mark.parametrize(
    ("html", "expected"),
    [
        (
            '<html><body><script id="kingdee-doc"></script></body></html>',
            "structured-reserved",
        ),
        (
            '<html><body><script type="application/kingdee-slide+json"></script>'
            "</body></html>",
            "structured-reserved",
        ),
        (
            '<html><body><div id="kingdee-editor-root"></div></body></html>',
            "structured-reserved",
        ),
        (
            '<html><body><div data-kd-binding="slide.title"></div></body></html>',
            "structured-reserved",
        ),
        (
            '<html><body data-integrity-hash="sha256:x"></body></html>',
            "structured-reserved",
        ),
        (
            _legacy_html(
                v1=True,
                editor_state="verified",
                source_status="verified",
            ),
            "legacy-v1-verified",
        ),
        (
            _legacy_html(
                v1=True,
                editor_state="validation-required",
                source_status="unverified",
                assurance="unverified",
                deck_hash=None,
            ),
            "legacy-v1-recognized-ineligible",
        ),
        (
            _legacy_html(
                v1=True,
                editor_state="edited-unvalidated",
                source_status="unverified",
                coverage="complete",
                assurance="rendered-source",
                deck_hash=None,
            ),
            "legacy-v1-recognized-ineligible",
        ),
        (
            _legacy_html(
                v1=True,
                editor_state="integrity-error",
                source_status="unverified",
                coverage="partial",
                assurance="primary-source-verified",
                deck_hash=None,
            ),
            "legacy-v1-recognized-ineligible",
        ),
        (_legacy_html(), "legacy-v0-compatible"),
        (
            "<html><body data-editor-state=\"validation-required\">"
            "<main>ordinary</main></body></html>",
            "ordinary",
        ),
    ],
)
def test_classifier_returns_closed_mutually_exclusive_kind(html: str, expected: str):
    assert classify_legacy_html(html) == expected


@pytest.mark.parametrize(
    ("editor_state", "coverage", "assurance"),
    [
        (editor_state, coverage, assurance)
        for editor_state in (
            "validation-required",
            "edited-unvalidated",
            "integrity-error",
        )
        for coverage in ("complete", "partial", "missing")
        for assurance in (
            "rendered-source",
            "primary-source-verified",
            "unverified",
        )
    ],
)
def test_classifier_accepts_every_closed_ineligible_v1_tuple(
    editor_state: str,
    coverage: str,
    assurance: str,
):
    html = _legacy_html(
        v1=True,
        editor_state=editor_state,
        source_status="unverified",
        coverage=coverage,
        assurance=assurance,
        deck_hash=None,
    )

    assert classify_legacy_html(html) == "legacy-v1-recognized-ineligible"


@pytest.mark.parametrize(
    "html",
    [
        _legacy_html(v1=True, editor_state="verified", source_status="verified", deck_hash=None),
        _legacy_html(
            v1=True,
            editor_state="validation-required",
            source_status="verified",
            deck_hash=None,
        ),
        _legacy_html(
            v1=True,
            editor_state="verified",
            source_status="unverified",
            deck_hash=None,
        ),
        _legacy_html(
            v1=True,
            editor_state="integrity-error",
            source_status="missing",
            deck_hash=None,
        ),
        _legacy_html(
            v1=True,
            editor_state="validation-required",
            source_status="unverified",
            assurance="unverified",
            deck_hash=HEX_A,
        ),
        _legacy_html(
            v1=True,
            editor_state="unknown",
            source_status="unverified",
            deck_hash=None,
        ),
        _legacy_html(v1=True, editor_state="verified", structure_hash="A" * 64),
        _legacy_html(v1=True, editor_state="verified").replace(
            ' data-kingdee-artifact-version="1"', ""
        ),
        _legacy_html().replace(' data-deck-id="legacy-deck"', ""),
        _legacy_html().replace(' data-structure-sha256="' + HEX_B + '"', ""),
    ],
)
def test_classifier_rejects_mixed_partial_or_noncanonical_kingdee_state(html: str):
    assert classify_legacy_html(html) == "malformed-kingdee"


def test_v1_candidate_never_falls_back_to_v0_or_ordinary():
    html = _legacy_html().replace(
        ' data-preset="Kingdee"',
        ' data-preset="Kingdee" data-kingdee-artifact="legacy"',
    )

    assert classify_legacy_html(html) == "malformed-kingdee"


def test_source_eligibility_issue_set_is_single_authoritative_closed_union():
    expected_meeting_general = {
        "meeting_source_trace_type",
        "meeting_source_trace_missing",
        "meeting_source_trace_entry",
        "meeting_source_trace_duplicate",
        "meeting_source_trace_invalid",
        "meeting_source_trace_uncovered",
        "source_trace_missing",
        "source_missing",
        "source_unverified",
    }

    actual = getattr(
        renderer_html,
        "LEGACY_SOURCE_ELIGIBILITY_ISSUE_CODES",
        None,
    )
    assert actual is not None, "authoritative source eligibility set is missing"
    assert actual == (
        SOURCE_ISSUE_CODES | expected_meeting_general
    )


def _complete_standard_input() -> dict[str, object]:
    return {
        "metadata": {
            "deck_id": "verified-standard",
            "title": "完整来源",
            "brand_profile": "kingdee-standard-v1",
        },
        "presentation_contract": {
            "audience": "管理团队",
            "objective": "形成决策",
            "decision_or_action": "批准方案",
            "duration_minutes": 5,
            "target_slides": 4,
            "long_deck_reason": "",
        },
        "source_registry": [
            {
                "id": "source-document",
                "kind": "rendered-source",
                "file_name": "source.html",
                "sha256": HEX_A,
                "assurance": "rendered-source",
            }
        ],
        "sections": [
            {
                "title": "结论",
                "slides": [
                    {
                        "title": "来源完整",
                        "intent": {
                            "evidence_refs": ["trace-title", "trace-body"],
                            "implication": "可以形成判断",
                        },
                        "source_refs": ["trace-title", "trace-body"],
                        "components": [
                            {
                                "kind": "statement",
                                "data": {"text": "正文来源完整"},
                                "source_refs": ["trace-body"],
                            }
                        ],
                    }
                ],
            }
        ],
        "closing": {},
        "legal": False,
        "source_trace": [
            {
                "id": "trace-title",
                "field_path": "sections[0].slides[0].title",
                "field_pointer": "/sections/0/slides/0/title",
                "source_excerpt": "来源完整",
                "transform": "copy",
                "verified": True,
                "missing": False,
                "source_id": "source-document",
                "locator": {"page": 1},
            },
            {
                "id": "trace-body",
                "field_path": "sections[0].slides[0].components[0].data.text",
                "field_pointer": "/sections/0/slides/0/components/0/data/text",
                "source_excerpt": "正文来源完整",
                "transform": "copy",
                "verified": True,
                "missing": False,
                "source_id": "source-document",
                "locator": {"page": 1},
            },
        ],
    }


def test_renderer_marks_only_fully_source_verified_legacy_v1_as_verified():
    deck = build_standard(_complete_standard_input())
    validated = validate_deck_or_raise(deck, scenario=STANDARD_SCENARIO)
    body = BeautifulSoup(renderer_html.render_deck(validated), "html.parser").body

    assert body["data-kingdee-artifact"] == "legacy"
    assert body["data-kingdee-artifact-version"] == "1"
    assert body["data-editor-state"] == "verified"
    assert body["data-source-trace-status"] == "verified"
    assert body["data-deck-sha256"] == validated.digest
    assert len(body["data-structure-sha256"]) == 64
    assert classify_legacy_html(str(body.parent)) == "legacy-v1-verified"


def test_renderer_marks_relaxed_source_output_ineligible_without_deck_hash():
    raw = _complete_standard_input()
    raw["source_registry"][0]["assurance"] = "unverified"
    deck = build_standard(raw)
    validated = validate_deck_or_raise(deck, scenario=STANDARD_SCENARIO)
    body = BeautifulSoup(renderer_html.render_deck(validated), "html.parser").body

    assert body["data-editor-state"] == "validation-required"
    assert body["data-source-trace-status"] == "unverified"
    assert not body.has_attr("data-deck-sha256")
    assert len(body["data-structure-sha256"]) == 64
    assert classify_legacy_html(str(body.parent)) == (
        "legacy-v1-recognized-ineligible"
    )


@pytest.mark.parametrize(
    ("source_trace", "issue_code"),
    [
        (["not-an-object"], "meeting_source_trace_entry"),
        (
            [
                {
                    "id": "trace-invalid",
                    "field_path": "meeting.title",
                    "source_excerpt": "经营大会",
                    "transform": "invalid",
                    "verified": True,
                    "missing": False,
                }
            ],
            "meeting_source_trace_invalid",
        ),
        (
            [
                {
                    "id": "trace-duplicate",
                    "field_path": "meeting.title",
                    "source_excerpt": "经营大会",
                    "transform": "copy",
                    "verified": True,
                    "missing": False,
                },
                {
                    "id": "trace-duplicate",
                    "field_path": "meeting.subtitle",
                    "source_excerpt": "经营复盘",
                    "transform": "copy",
                    "verified": True,
                    "missing": False,
                },
            ],
            "meeting_source_trace_duplicate",
        ),
    ],
)
def test_fatal_meeting_source_trace_never_reaches_validated_renderer(
    source_trace: list[object],
    issue_code: str,
):
    raw = _meeting_raw()
    raw["source_trace"] = source_trace
    model = normalize_meeting(raw)

    assert issue_code in {
        issue.code for issue in model.normalization_report.fatal
    }
    with pytest.raises(ContractError, match=issue_code):
        plan_meeting(model)


def test_warning_only_meeting_source_gaps_render_as_ineligible_legacy_v1():
    model = normalize_meeting(_meeting_raw())
    deck = plan_meeting(model)
    validated = validate_deck_or_raise(
        deck,
        scenario=MEETING_REPORT_SCENARIO,
        model=model,
    )
    rendered = renderer_html.render_deck(validated)
    body = BeautifulSoup(rendered, "html.parser").body

    assert body["data-editor-state"] == "validation-required"
    assert body["data-source-trace-status"] == "unverified"
    assert not body.has_attr("data-deck-sha256")
    assert classify_legacy_html(rendered) == "legacy-v1-recognized-ineligible"


@pytest.mark.parametrize(
    "metadata",
    [
        {"title": "direct", "confidentiality": "内部资料"},
        {"title": "direct"},
    ],
)
def test_direct_ir_legacy_body_always_writes_canonical_classification(
    metadata: dict[str, object],
):
    deck = KingdeeDeck(
        deck_id="direct-ir-classification",
        scenario="standard",
        metadata={
            **metadata,
            "brand_profile": "kingdee-standard-v1",
        },
        slides=(
            Slide(id="cover", role="cover", title="Direct IR"),
            Slide(id="closing", role="closing", title="谢谢"),
        ),
    )
    validated = validate_deck_or_raise(deck, scenario=STANDARD_SCENARIO)
    rendered = renderer_html.render_deck(validated)
    body = BeautifulSoup(rendered, "html.parser").body

    assert body["data-classification"] == "04-internal"
    assert classify_legacy_html(rendered) != "malformed-kingdee"


def test_standard_closing_preview_is_digest_only_and_zero_write(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    sentinel = "SENSITIVE-CLOSING-7f0b3351"
    closing = (
        '<section class="slide closing" data-role="closing" '
        f'data-slide-title="{sentinel}" data-notes="{sentinel}-notes">'
        '<div class="closing-content">'
        f'<h2 class="closing-title">{sentinel}</h2>'
        f'<p class="closing-subtitle">{sentinel}-subtitle</p>'
        "</div>"
        '<img class="closing-wordmark" src="data:image/png;base64,AA==" alt="">'
        "</section>"
    )
    html = _legacy_html(closing=closing)
    output = tmp_path / "output.html"
    output.write_text("keep-existing", encoding="utf-8")
    before_bytes = output.read_bytes()
    before_mtime = output.stat().st_mtime_ns

    result = migrate_legacy_file(
        tmp_path / "input.html",
        output,
        html=html,
        confirm_remove_standard_closing_content=False,
        executed_at=NOW,
    )
    captured = capsys.readouterr()
    serialized = (
        repr(result)
        + json.dumps(result.report, ensure_ascii=False, sort_keys=True)
        + captured.out
        + captured.err
    )

    assert not result.ok
    assert result.html is None
    assert sentinel not in serialized
    assert output.read_bytes() == before_bytes
    assert output.stat().st_mtime_ns == before_mtime
    assert {
        key
        for item in result.report
        for key in item
    } <= {
        "code",
        "kind",
        "field",
        "selector",
        "count",
        "digest",
        "copies",
        "inputSha256",
        "outputSha256",
        "confirmationOption",
        "confirmed",
        "executedAt",
    }
    title = next(item for item in result.report if item.get("field") == "title")
    assert title["digest"] == "sha256:" + hashlib.sha256(
        sentinel.encode("utf-8")
    ).hexdigest()


@pytest.mark.parametrize(
    "html",
    [
        _legacy_html().replace(
            "</section></div></main>",
            '<div data-source-ref="SENSITIVE-FAILURE">SENSITIVE-FAILURE</div>'
            "</section></div></main>",
        ),
        _legacy_html().replace(
            "④ 内部公开 请勿外传",
            "SENSITIVE-FAILURE",
        ),
        _legacy_html(
            scenario="meeting-report",
            cover=(
                '<section class="slide cover" data-role="cover" '
                'data-slide-title="SENSITIVE-FAILURE" data-notes="">'
                '<div data-cover-field="year">2026</div>'
                '<p data-cover-field="date_location"></p>'
                '<h1 data-cover-field="title">SENSITIVE-FAILURE</h1>'
                '<span data-cover-field="classification">'
                "④ 内部公开 请勿外传</span></section>"
            ),
        ),
    ],
)
def test_all_migration_failures_are_nondisclosing_and_atomic(
    html: str,
    tmp_path: Path,
):
    existing = tmp_path / "existing.html"
    existing.write_text("keep-existing", encoding="utf-8")
    before = existing.read_bytes()
    before_mtime = existing.stat().st_mtime_ns

    result = migrate_legacy_file(
        tmp_path / "input.html",
        existing,
        html=html,
        confirm_remove_standard_closing_content=True,
        executed_at=NOW,
    )
    serialized = repr(result) + json.dumps(result.report, ensure_ascii=False)

    assert not result.ok
    assert result.html is None
    assert "SENSITIVE-FAILURE" not in serialized
    assert existing.read_bytes() == before
    assert existing.stat().st_mtime_ns == before_mtime

    missing = tmp_path / "missing.html"
    second = migrate_legacy_file(
        tmp_path / "input.html",
        missing,
        html=html,
        confirm_remove_standard_closing_content=True,
        executed_at=NOW,
    )
    assert not second.ok
    assert not missing.exists()


def test_migration_raised_exception_channel_never_discloses_removed_copy(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
):
    sentinel = "SENSITIVE-EXCEPTION-07da8776"
    closing = (
        '<section class="slide closing" data-role="closing" '
        f'data-slide-title="{sentinel}" data-notes="{sentinel}">'
        '<div class="closing-content">'
        f'<h2 class="closing-title">{sentinel}</h2>'
        f'<p class="closing-subtitle">{sentinel}</p>'
        "</div></section>"
    )
    output = tmp_path / "existing.html"
    output.write_text("keep-existing", encoding="utf-8")
    before = output.read_bytes()
    module = importlib.import_module("scripts.migrate_legacy_html")

    def fail_replace(source: str, target: Path) -> None:
        raise OSError(sentinel)

    monkeypatch.setattr(module.os, "replace", fail_replace)

    with pytest.raises(OSError) as caught:
        migrate_legacy_file(
            tmp_path / "input.html",
            output,
            html=_legacy_html(closing=closing),
            confirm_remove_standard_closing_content=True,
            executed_at=NOW,
        )

    captured = capsys.readouterr()
    serialized = (
        str(caught.value)
        + repr(caught.value)
        + repr(caught.value.__cause__)
        + repr(caught.value.__context__)
        + captured.out
        + captured.err
    )
    assert sentinel not in serialized
    assert caught.value.__cause__ is None
    assert caught.value.__context__ is None
    assert output.read_bytes() == before


def test_surrogate_content_returns_closed_nondisclosing_failure():
    sentinel = "SENSITIVE-SURROGATE-2f8c112b"
    invalid = sentinel + "\ud800"
    closing = (
        '<section class="slide closing" data-role="closing" '
        f'data-slide-title="{invalid}" data-notes="{invalid}">'
        '<div class="closing-content">'
        f'<h2 class="closing-title">{invalid}</h2>'
        f'<p class="closing-subtitle">{invalid}</p>'
        "</div></section>"
    )

    result = migrate_legacy_html_text(
        _legacy_html(closing=closing),
        confirm_remove_standard_closing_content=True,
        executed_at=NOW,
    )
    serialized = repr(result) + json.dumps(result.report, ensure_ascii=True)

    assert not result.ok
    assert result.html is None
    assert sentinel not in serialized


def test_invalid_utf8_file_and_cli_return_closed_nondisclosing_failure(
    tmp_path: Path,
):
    sentinel = "SENSITIVE-INVALID-UTF8-6d204ee1"
    source = tmp_path / "input.html"
    source.write_bytes(
        b"<html><body>" + sentinel.encode("ascii") + b"\xff</body></html>"
    )
    output = tmp_path / "existing.html"
    output.write_text("keep-existing", encoding="utf-8")
    before = output.read_bytes()
    before_mtime = output.stat().st_mtime_ns

    result = migrate_legacy_file(
        source,
        output,
        executed_at=NOW,
    )
    serialized = repr(result) + json.dumps(result.report, ensure_ascii=True)
    completed = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts/migrate_legacy_html.py"),
            str(source),
            str(tmp_path / "cli-output.html"),
        ],
        cwd=ROOT,
        env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "PYTHONPATH": "."},
        check=False,
        capture_output=True,
        text=True,
    )

    assert not result.ok
    assert result.html is None
    assert sentinel not in serialized
    assert output.read_bytes() == before
    assert output.stat().st_mtime_ns == before_mtime
    assert completed.returncode == 2
    assert sentinel not in completed.stdout
    assert sentinel not in completed.stderr
    assert not (tmp_path / "cli-output.html").exists()


@pytest.mark.parametrize(
    "stage",
    ["read", "mkdir", "mkstemp", "replace-cleanup"],
)
def test_all_migration_io_stages_sanitize_exceptions_and_preserve_outputs(
    stage: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    sentinel = f"SENSITIVE-IO-{stage}-83bca3"
    module = importlib.import_module("scripts.migrate_legacy_html")

    def fail(*args, **kwargs):
        raise OSError(sentinel)

    if stage == "read":
        monkeypatch.setattr(Path, "read_text", fail)
        html = None
    else:
        html = _legacy_html()
        if stage == "mkdir":
            monkeypatch.setattr(Path, "mkdir", fail)
        elif stage == "mkstemp":
            monkeypatch.setattr(module.tempfile, "mkstemp", fail)
        else:
            monkeypatch.setattr(module.os, "replace", fail)
            monkeypatch.setattr(module.os, "unlink", fail)

    existing = tmp_path / "existing.html"
    existing.write_text("keep-existing", encoding="utf-8")
    before = existing.read_bytes()
    before_mtime = existing.stat().st_mtime_ns

    for output in (existing, tmp_path / "missing.html"):
        with pytest.raises(OSError) as caught:
            migrate_legacy_file(
                tmp_path / "input.html",
                output,
                html=html,
                confirm_remove_standard_closing_content=True,
                executed_at=NOW,
            )
        serialized = (
            str(caught.value)
            + repr(caught.value)
            + repr(caught.value.__cause__)
            + repr(caught.value.__context__)
        )
        assert sentinel not in serialized
        assert caught.value.__cause__ is None
        assert caught.value.__context__ is None

    assert existing.read_bytes() == before
    assert existing.stat().st_mtime_ns == before_mtime
    assert not (tmp_path / "missing.html").exists()


def test_real_path_io_failures_are_closed_and_nondisclosing_in_cli(
    tmp_path: Path,
):
    sentinel = "SENSITIVE-PATH-IO-251f70"
    valid_input = tmp_path / "input.html"
    valid_input.write_text(_legacy_html(), encoding="utf-8")
    missing_input = tmp_path / f"{sentinel}-missing.html"
    blocker = tmp_path / f"{sentinel}-not-a-directory"
    blocker.write_text("blocker", encoding="utf-8")
    cases = [
        (missing_input, tmp_path / "missing-input-output.html"),
        (valid_input, blocker / "output.html"),
    ]

    for source, output in cases:
        completed = subprocess.run(
            [
                sys.executable,
                str(ROOT / "scripts/migrate_legacy_html.py"),
                str(source),
                str(output),
            ],
            cwd=ROOT,
            env={
                **os.environ,
                "PYTHONDONTWRITEBYTECODE": "1",
                "PYTHONPATH": ".",
            },
            check=False,
            capture_output=True,
            text=True,
        )

        assert completed.returncode == 2
        assert sentinel not in completed.stdout
        assert sentinel not in completed.stderr
        assert not output.exists()


def test_confirmed_standard_closing_migration_removes_copy_and_never_upgrades():
    sentinel = "SENSITIVE-CLOSING-d39c83a2"
    closing = (
        '<section class="slide closing" data-role="closing" '
        f'data-slide-title="{sentinel}" data-notes="">'
        '<div class="closing-content">'
        f'<h2 class="closing-title">{sentinel}</h2>'
        '<p class="closing-subtitle"></p>'
        "</div>"
        '<img class="closing-wordmark" src="data:image/png;base64,AA==" alt="">'
        "</section>"
    )

    result = migrate_legacy_html_text(
        _legacy_html(closing=closing),
        confirm_remove_standard_closing_content=True,
        executed_at=NOW,
    )

    assert result.ok
    assert result.html is not None
    assert sentinel not in result.html
    body = BeautifulSoup(result.html, "html.parser").body
    assert body["data-kingdee-artifact"] == "legacy"
    assert body["data-kingdee-artifact-version"] == "1"
    assert body["data-editor-state"] == "validation-required"
    assert body["data-source-trace-status"] == "unverified"
    assert not body.has_attr("data-deck-sha256")
    assert body["data-structure-sha256"] == HEX_B
    assert classify_legacy_html(result.html) == "legacy-v1-recognized-ineligible"


@pytest.mark.parametrize(
    ("profile", "closing"),
    [
        (
            "kingdee-standard-v1",
            '<section class="slide closing" data-role="closing" '
            'data-slide-title="谢谢" data-notes="">'
            '<div class="closing-content"><h2 class="closing-title">谢谢</h2>'
            '<p class="closing-subtitle"></p></div>'
            '<img class="closing-wordmark" src="data:image/png;base64,AA==" alt="">'
            "</section>",
        ),
        (
            "group-standard-2024",
            '<section class="slide closing" data-role="closing" '
            'data-slide-title="谢谢" data-notes="" role="img" aria-label="致谢页">'
            '<img class="closing-wordmark" src="data:image/png;base64,AA==" alt="">'
            "</section>",
        ),
    ],
)
def test_current_pre_v1_closing_structures_are_migratable(
    profile: str, closing: str
):
    result = migrate_legacy_html_text(
        _legacy_html(profile=profile, closing=closing),
        confirm_remove_standard_closing_content=False,
        executed_at=NOW,
    )

    assert result.ok
    assert result.html is not None
    assert classify_legacy_html(result.html) == "legacy-v1-recognized-ineligible"


def _meeting_cover(*, year: str, date: str, title: str) -> str:
    return (
        '<section class="slide cover" data-role="cover" '
        f'data-slide-title="{title}" data-notes="">'
        f'<div data-cover-field="year">{year}</div>'
        f'<p data-cover-field="date_location">{date}</p>'
        f'<h1 data-cover-field="title">{title}</h1>'
        '<span data-cover-field="classification">④ 内部公开 请勿外传</span>'
        "</section>"
    )


def test_meeting_migration_requires_equal_in_range_year_candidates():
    result = migrate_legacy_html_text(
        _legacy_html(
            scenario="meeting-report",
            cover=_meeting_cover(
                year="2026",
                date="2026.07 · 深圳",
                title="2026年经营大会",
            ),
        ),
        executed_at=NOW,
    )

    assert result.ok
    assert result.html is not None
    cover = BeautifulSoup(result.html, "html.parser").select_one(
        '[data-role="cover"]'
    )
    assert cover.select_one('[data-cover-field="year"]').get_text(strip=True) == (
        "2026"
    )
    assert cover.select_one('[data-cover-field="title"]').get_text(strip=True) == (
        "经营大会"
    )


@pytest.mark.parametrize(
    "cover",
    [
        _meeting_cover(year="2026", date="", title="2026年经营大会"),
        _meeting_cover(year="2026", date="2026.07 · 深圳", title=""),
    ],
)
def test_meeting_migration_rejects_any_present_empty_year_source_binding(
    cover: str,
):
    result = migrate_legacy_html_text(
        _legacy_html(scenario="meeting-report", cover=cover),
        executed_at=NOW,
    )

    assert not result.ok
    assert result.html is None


@pytest.mark.parametrize("whitespace", [" ", "\t", " \t "])
@pytest.mark.parametrize("field", ["date_location", "title"])
def test_meeting_migration_rejects_present_whitespace_only_binding_atomically(
    whitespace: str,
    field: str,
    tmp_path: Path,
):
    values = {
        "year": "2026",
        "date_location": "2026.07 · 深圳",
        "title": "2026年经营大会",
    }
    values[field] = whitespace
    html = _legacy_html(
        scenario="meeting-report",
        cover=_meeting_cover(
            year=values["year"],
            date=values["date_location"],
            title=values["title"],
        ),
    )
    output = tmp_path / "existing.html"
    output.write_text("keep-existing", encoding="utf-8")
    before = output.read_bytes()
    before_mtime = output.stat().st_mtime_ns

    result = migrate_legacy_file(
        tmp_path / "input.html",
        output,
        html=html,
        executed_at=NOW,
    )

    assert not result.ok
    assert result.html is None
    assert output.read_bytes() == before
    assert output.stat().st_mtime_ns == before_mtime


@pytest.mark.parametrize(
    "cover",
    [
        (
            '<section class="slide cover" data-role="cover" '
            'data-slide-title="2026年经营大会" data-notes="">'
            '<h1 data-cover-field="title">'
            '<span data-cover-field="year">2026</span>年经营大会</h1>'
            '<p data-cover-field="date_location">2026.07 · 深圳</p>'
            '<span data-cover-field="classification">'
            "④ 内部公开 请勿外传</span></section>"
        ),
        (
            '<section class="slide cover" data-role="cover" '
            'data-slide-title="2026年经营大会" data-notes="">'
            '<h1 data-cover-field="title">2026年经营大会</h1>'
            '<p data-cover-field="date_location">'
            '<span data-cover-field="year">2026</span>.07 · 深圳</p>'
            '<span data-cover-field="classification">'
            "④ 内部公开 请勿外传</span></section>"
        ),
    ],
)
def test_meeting_migration_rejects_nested_year_authority_binding(cover: str):
    result = migrate_legacy_html_text(
        _legacy_html(scenario="meeting-report", cover=cover),
        executed_at=NOW,
    )

    assert not result.ok
    assert result.html is None


@pytest.mark.parametrize(
    ("year", "date", "title"),
    [
        ("2025", "2026.07 · 深圳", "2026年经营大会"),
        ("1899", "1899.07 · 深圳", "1899年经营大会"),
        ("2100", "2100.07 · 深圳", "2100年经营大会"),
        ("9999", "9999.07 · 深圳", "9999年经营大会"),
        ("2026", "2026.07 · 深圳", "20年回顾"),
    ],
)
def test_meeting_migration_rejects_conflicting_out_of_range_or_ambiguous_year(
    year: str, date: str, title: str
):
    result = migrate_legacy_html_text(
        _legacy_html(
            scenario="meeting-report",
            cover=_meeting_cover(year=year, date=date, title=title),
        ),
        executed_at=NOW,
    )

    assert not result.ok
    assert result.html is None


def test_standard_migration_rejects_year_binding():
    cover = (
        '<section class="slide cover" data-role="cover" '
        'data-slide-title="年度汇报" data-notes="">'
        '<div data-cover-field="year">2026</div>'
        '<h1 data-cover-field="title">年度汇报</h1>'
        '<span data-cover-field="classification">④ 内部公开 请勿外传</span>'
        "</section>"
    )

    result = migrate_legacy_html_text(
        _legacy_html(cover=cover),
        executed_at=NOW,
    )

    assert not result.ok
    assert result.html is None


def test_classification_alias_equal_normalizes_and_conflict_is_zero_output():
    equal = _legacy_html().replace(
        '<span data-cover-field="classification">④ 内部公开 请勿外传</span>',
        '<span data-cover-field="classification">④ 内部公开 请勿外传</span>'
        '<span data-cover-field="confidentiality">内部资料</span>',
    )
    conflict = equal.replace("内部资料", "公开")

    migrated = migrate_legacy_html_text(equal, executed_at=NOW)
    rejected = migrate_legacy_html_text(conflict, executed_at=NOW)

    assert migrated.ok
    cover = BeautifulSoup(migrated.html, "html.parser").select_one(
        '[data-role="cover"]'
    )
    assert len(cover.select('[data-cover-field="classification"]')) == 1
    assert not cover.select('[data-cover-field="confidentiality"]')
    assert not rejected.ok
    assert rejected.html is None


@pytest.mark.parametrize(
    "binding",
    [
        (
            '<span data-cover-field="confidentiality">'
            '<span data-cover-field="classification">'
            "④ 内部公开 请勿外传"
            "</span></span>"
        ),
        (
            '<span data-cover-field="classification">'
            '<span data-cover-field="confidentiality">'
            "④ 内部公开 请勿外传"
            "</span></span>"
        ),
    ],
)
def test_migration_rejects_nested_classification_authority_bindings(
    binding: str,
):
    cover = (
        '<section class="slide cover" data-role="cover" '
        'data-slide-title="年度汇报" data-notes="">'
        '<h1 data-cover-field="title">年度汇报</h1>'
        f"{binding}</section>"
    )

    result = migrate_legacy_html_text(
        _legacy_html(cover=cover),
        executed_at=NOW,
    )

    assert not result.ok
    assert result.html is None


def test_public_classification_with_empty_display_label_is_migratable():
    html = _legacy_html(
        v1=True,
        editor_state="verified",
        source_status="verified",
    ).replace(
        'data-classification="04-internal"',
        'data-classification="public"',
    ).replace(
        '<span data-cover-field="classification">④ 内部公开 请勿外传</span>',
        '<span data-cover-field="classification"></span>',
    )

    result = migrate_legacy_html_text(html, executed_at=NOW)

    assert result.ok
    assert result.html is not None
    body = BeautifulSoup(result.html, "html.parser").body
    assert body["data-classification"] == "public"
    assert (
        body.select_one('[data-cover-field="classification"]').get_text()
        == ""
    )


def test_missing_cover_classification_binding_returns_closed_zero_output_failure():
    html = _legacy_html().replace(
        '<span data-cover-field="classification">④ 内部公开 请勿外传</span>',
        "",
    )

    result = migrate_legacy_html_text(html, executed_at=NOW)

    assert not result.ok
    assert result.html is None
    assert result.report
    assert {
        key
        for item in result.report
        for key in item
    } <= {
        "code",
        "kind",
        "field",
        "selector",
        "count",
        "digest",
        "copies",
        "inputSha256",
        "outputSha256",
        "confirmationOption",
        "confirmed",
        "executedAt",
    }


def test_unknown_cover_or_closing_structure_fails_closed():
    unknown_cover = _legacy_html().replace(
        "</section>",
        '<span data-cover-field="unknown">x</span></section>',
        1,
    )
    unknown_closing = _legacy_html().replace(
        "</section></div></main>",
        '<div class="closing-extra">x</div></section></div></main>',
    )

    assert not migrate_legacy_html_text(unknown_cover, executed_at=NOW).ok
    assert not migrate_legacy_html_text(unknown_closing, executed_at=NOW).ok


@pytest.mark.parametrize(
    "unknown",
    [
        '<div data-source-ref="secret-source">SECRET</div>',
        "<div>UNKNOWN</div>",
    ],
)
def test_standard_closing_rejects_unknown_descendants_without_output(unknown: str):
    html = _legacy_html().replace(
        "</section></div></main>",
        f"{unknown}</section></div></main>",
    )

    result = migrate_legacy_html_text(
        html,
        confirm_remove_standard_closing_content=True,
        executed_at=NOW,
    )

    assert not result.ok
    assert result.html is None


def test_standard_closing_requires_title_authority_in_the_input():
    closing = (
        '<section class="slide closing" data-role="closing" data-notes="">'
        '<img class="closing-wordmark" src="data:image/png;base64,AA==" alt="">'
        "</section>"
    )

    result = migrate_legacy_html_text(
        _legacy_html(closing=closing),
        executed_at=NOW,
    )

    assert not result.ok
    assert result.html is None


@pytest.mark.parametrize(
    "attributes",
    [
        'data-editor-state="validation-required"',
        'data-kingdee-artifact="legacy"',
        'data-kingdee-artifact-version="1"',
        (
            'data-kingdee-artifact="legacy" '
            'data-kingdee-artifact-version="1"'
        ),
    ],
)
def test_v0_classifier_rejects_document_level_state_or_v1_markers_outside_body(
    attributes: str,
):
    html = _legacy_html().replace(
        '<main class="deck-viewport"',
        f'<main {attributes} class="deck-viewport"',
    )

    assert classify_legacy_html(html) == "malformed-kingdee"


def _meeting_raw(**meeting_overrides) -> dict[str, object]:
    meeting = {
        "title": "经营大会",
        "subtitle": "经营复盘",
        "group": "第一组",
    }
    meeting.update(meeting_overrides)
    return {
        "meeting": meeting,
        "topics": [
            {
                "title": "议题一",
                "question": "如何推进增长？",
                "recommendations": ["聚焦客户价值"],
            }
        ],
    }


def test_registered_schemas_close_meeting_year_and_standard_closing():
    meeting_schema = json.loads(
        (
            ROOT / "kingdee_slide/scenarios/meeting_report/schema.json"
        ).read_text(encoding="utf-8")
    )
    standard_schema = json.loads(
        (
            ROOT / "kingdee_slide/scenarios/standard/schema.json"
        ).read_text(encoding="utf-8")
    )

    assert meeting_schema["properties"]["meeting"]["properties"]["year"] == {
        "type": "integer",
        "minimum": 1900,
        "maximum": 2099,
    }
    assert standard_schema["properties"]["closing"] == {
        "type": "object",
        "maxProperties": 0,
        "additionalProperties": False,
    }


@pytest.mark.parametrize("year", [1900, 2099])
def test_meeting_year_accepts_exact_integer_boundaries(year: int):
    model = normalize_meeting(_meeting_raw(year=year))

    assert model.metadata["year"] == year
    assert model.meeting.title == "经营大会"


@pytest.mark.parametrize("year", [True, 1899, 2100, 2026.0, "2026"])
def test_meeting_year_rejects_bool_range_float_and_string(year):
    with pytest.raises(ContractError, match=r"meeting\.year|year"):
        normalize_meeting(_meeting_raw(year=year))


def test_explicit_meeting_year_strips_only_equal_literal_title_prefix():
    model = normalize_meeting(_meeting_raw(year=2026, title="2026年经营大会"))

    assert model.metadata["year"] == 2026
    assert model.meeting.title == "经营大会"

    with pytest.raises(ContractError, match="year"):
        normalize_meeting(_meeting_raw(year=2025, title="2026年经营大会"))


@pytest.mark.parametrize(
    "title",
    ["2026年度大会", "2026大会", "2026--大会", "20年回顾"],
)
def test_meeting_year_like_malformed_title_fails_closed(title: str):
    with pytest.raises(ContractError, match="year|title"):
        normalize_meeting(_meeting_raw(year=2026, title=title))


def test_missing_meeting_year_never_infers_or_strips_title():
    model = normalize_meeting(_meeting_raw(title="2026年经营大会"))

    assert model.metadata["year"] is None
    assert model.meeting.title == "2026年经营大会"


def test_generated_meeting_cover_uses_explicit_year_and_canonical_classification():
    model = normalize_meeting(_meeting_raw(year=2026, title="2026年经营大会"))
    deck = plan_meeting(model)
    validated = validate_deck_or_raise(deck, scenario=MEETING_REPORT_SCENARIO)
    cover = BeautifulSoup(
        renderer_html.render_deck(validated), "html.parser"
    ).select_one('[data-role="cover"]')

    assert cover.select_one('[data-cover-field="year"]').get_text(strip=True) == (
        "2026"
    )
    assert cover.select_one('[data-cover-field="title"]').get_text(strip=True) == (
        "经营大会"
    )
    assert len(cover.select('[data-cover-field="classification"]')) == 1
    assert not cover.select('[data-cover-field="confidentiality"]')


def test_identity_v1_dual_classification_is_rejected_even_when_equal():
    raw = json.loads(
        (
            Path(__file__).resolve().parents[2]
            / "tests/fixtures/meeting-identity-v1.json"
        ).read_text(encoding="utf-8")
    )
    raw["meeting"]["classification"] = "04-internal"
    raw["meeting"]["confidentiality"] = "内部资料"

    with pytest.raises(ContractError, match="classification|confidentiality"):
        normalize_meeting(raw)


def test_identity_absent_equal_classification_alias_normalizes_to_canonical():
    model = normalize_meeting(
        _meeting_raw(
            classification="04-internal",
            confidentiality="内部资料",
        )
    )

    assert model.metadata["classification"] == "04-internal"
    assert model.metadata["_classification_source"] == "explicit"
    assert "confidentiality" not in model.metadata


@pytest.mark.parametrize(
    "closing",
    [
        {"title": "谢谢"},
        {"subtitle": "共创未来"},
        {"notes": "speaker only"},
        {"source_refs": ["trace-1"]},
    ],
)
def test_standard_raw_closing_rejects_every_nonempty_field_before_planner(
    closing: dict[str, object],
):
    raw = _complete_standard_input()
    raw["closing"] = closing

    with pytest.raises(ContractError, match="closing"):
        normalize_standard(raw)


@pytest.mark.parametrize("identity_version", [None, 1])
def test_standard_raw_metadata_year_is_rejected_before_normalization(
    identity_version: int | None,
):
    raw = (
        _complete_standard_input()
        if identity_version is None
        else yaml.safe_load(
            (ROOT / "tests/fixtures/standard-identity-v1.yaml").read_text(
                encoding="utf-8"
            )
        )
    )
    raw["metadata"]["year"] = 2026

    with pytest.raises(ContractError, match="year|metadata"):
        normalize_standard(raw)


@pytest.mark.parametrize("profile", ["kingdee-standard-v1", "group-standard-2024"])
def test_standard_closing_is_exact_template_for_both_profiles(profile: str):
    raw = _complete_standard_input()
    raw["metadata"]["brand_profile"] = profile
    model = normalize_standard(raw)
    deck = plan_standard(model)
    closing = next(slide for slide in deck.slides if slide.role == "closing")

    assert model.closing == {}
    assert closing.title == "谢谢"
    assert closing.subtitle == ""
    assert closing.notes == ""
    assert closing.source_refs == ()
    assert closing.components == ()
    assert closing.layout == ""

    validated = validate_deck_or_raise(deck, scenario=STANDARD_SCENARIO)
    closing_dom = BeautifulSoup(
        renderer_html.render_deck(validated), "html.parser"
    ).select_one('[data-role="closing"]')
    assert not closing_dom.select(
        ".closing-content, .closing-title, .closing-subtitle"
    )


def test_standard_policy_is_model_aware_and_rejects_tampered_closing_copy():
    model = normalize_standard(_complete_standard_input())
    deck = plan_standard(model)
    slides = tuple(
        replace(slide, subtitle="forged")
        if slide.role == "closing"
        else slide
        for slide in deck.slides
    )
    tampered = replace(deck, slides=slides)

    report = STANDARD_SCENARIO.validate(model, tampered)

    assert not report.ok
    assert any("closing" in issue.code for issue in report.issues)


def test_standard_policy_rejects_a_missing_template_closing():
    model = normalize_standard(_complete_standard_input())
    deck = plan_standard(model)
    tampered = replace(
        deck,
        slides=tuple(slide for slide in deck.slides if slide.role != "closing"),
    )

    report = STANDARD_SCENARIO.validate(model, tampered)

    assert not report.ok
    assert any("closing" in issue.code for issue in report.issues)


@pytest.mark.parametrize("rogue", [False, True])
@pytest.mark.parametrize("model_aware", [False, True])
def test_standard_policy_rejects_duplicate_closing_pages(
    rogue: bool,
    model_aware: bool,
):
    model = normalize_standard(_complete_standard_input())
    deck = plan_standard(model)
    closing = next(slide for slide in deck.slides if slide.role == "closing")
    duplicate = (
        replace(
            closing,
            id="rogue-closing",
            title="敏感伪造标题",
            subtitle="敏感副标题",
            notes="敏感备注",
        )
        if rogue
        else replace(closing, id="duplicate-closing")
    )
    tampered = replace(
        deck,
        slides=deck.slides[:-1] + (duplicate, closing),
    )

    report = STANDARD_SCENARIO.validate(
        model if model_aware else None,
        tampered,
    )

    assert not report.ok
    assert any("closing" in issue.code for issue in report.issues)


@pytest.mark.parametrize(
    "issue_code",
    [
        "standard_source_trace_missing",
        "standard_source_trace_uncovered",
        "standard_source_ref_missing",
    ],
)
def test_standard_non_strict_source_issue_always_renders_ineligible_legacy(
    issue_code: str,
):
    raw = _complete_standard_input()
    slide = raw["sections"][0]["slides"][0]
    if issue_code == "standard_source_trace_missing":
        raw["source_trace"] = []
        slide["source_refs"] = []
        slide["intent"]["evidence_refs"] = []
        for component in slide["components"]:
            component["source_refs"] = []
    elif issue_code == "standard_source_trace_uncovered":
        raw["source_trace"][0]["field_path"] = (
            "sections[0].slides[0].subtitle"
        )
        raw["source_trace"][0]["field_pointer"] = (
            "/sections/0/slides/0/subtitle"
        )
    else:
        slide["source_refs"] = []

    model = normalize_standard(raw)
    deck = plan_standard(model)
    validated = validate_deck_or_raise(
        deck,
        scenario=STANDARD_SCENARIO,
        model=model,
    )
    rendered = renderer_html.render_deck(validated)
    body = BeautifulSoup(rendered, "html.parser").body

    assert issue_code in validated.report.codes
    assert body["data-editor-state"] == "validation-required"
    assert body["data-source-trace-status"] == "unverified"
    assert not body.has_attr("data-deck-sha256")
    assert classify_legacy_html(rendered) == "legacy-v1-recognized-ineligible"
