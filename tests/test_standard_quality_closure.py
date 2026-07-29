from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import pytest
import yaml

from kingdee_slide.pipeline import generate_file
from kingdee_slide.renderer.html import render_deck
from kingdee_slide.scenarios.meeting_report import normalize_meeting
from kingdee_slide.scenarios.standard import STANDARD_SCENARIO
from kingdee_slide.validation.ir import validate_deck_or_raise
from kingdee_slide.validation.issues import ValidationReport


def _passing_browser_runner(path: Path) -> ValidationReport:
    assert path.is_file()
    assert path.read_text(encoding="utf-8").startswith("<!doctype html>")
    return ValidationReport()


def _write_yaml(path: Path, payload: dict[str, Any]) -> None:
    path.write_text(
        yaml.safe_dump(payload, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )


def _trace(
    *,
    trace_id: str,
    field_path: str,
    field_pointer: str,
    excerpt: str,
    page: int,
) -> dict[str, Any]:
    return {
        "id": trace_id,
        "field_path": field_path,
        "field_pointer": field_pointer,
        "source_excerpt": excerpt,
        "transform": "copy",
        "verified": True,
        "missing": False,
        "source_id": "old-html",
        "locator": {"page": page},
    }


def _complete_standard_input(content_count: int = 1) -> dict[str, Any]:
    slides: list[dict[str, Any]] = []
    traces: list[dict[str, Any]] = []
    for index in range(content_count):
        title = f"第 {index + 1} 个结论由来源事实支撑"
        statement = f"第 {index + 1} 项来源事实说明平台能力已经进入业务流程"
        title_ref = f"trace-title-{index + 1:02d}"
        body_ref = f"trace-body-{index + 1:02d}"
        page = index + 4
        slides.append(
            {
                "title": title,
                "layout": "wide",
                "intent": {
                    "evidence_refs": [title_ref, body_ref],
                    "implication": "该事实帮助管理者形成明确的平台选择判断",
                },
                "source_refs": [title_ref, body_ref],
                "components": [
                    {
                        "kind": "statement",
                        "data": {"text": statement},
                        "source_refs": [body_ref],
                    }
                ],
            }
        )
        traces.extend(
            (
                _trace(
                    trace_id=title_ref,
                    field_path=f"sections[0].slides[{index}].title",
                    field_pointer=f"/sections/0/slides/{index}/title",
                    excerpt=title,
                    page=page,
                ),
                _trace(
                    trace_id=body_ref,
                    field_path=f"sections[0].slides[{index}].components[0].data.text",
                    field_pointer=(
                        f"/sections/0/slides/{index}/components/0/data/text"
                    ),
                    excerpt=statement,
                    page=page,
                ),
            )
        )
    return {
        "metadata": {
            "deck_id": "quality-closure",
            "title": "企业办公平台重塑",
            "subtitle": "AI 提效浪潮下的选型判断",
            "department": "金蝶云之家",
            "speaker": "示例汇报人",
        },
        "presentation_contract": {
            "audience": "企业管理者与数字化负责人",
            "objective": "解释企业办公平台在 AI 时代的选型变化",
            "decision_or_action": "形成平台评估框架",
            "duration_minutes": 20,
            "target_slides": content_count + 3,
            "long_deck_reason": "",
        },
        "source_registry": [
            {
                "id": "old-html",
                "kind": "rendered-source",
                "file_name": "旧版演示.html",
                "sha256": "a" * 64,
                "assurance": "rendered-source",
            }
        ],
        "sections": [{"title": "判断依据", "slides": slides}],
        "closing": {},
        "legal": False,
        "source_trace": traces,
    }


def _issues_with_code(result: Any, code: str) -> list[Any]:
    return [issue for issue in result.report.issues if issue.code == code]


def _standard_input_with_component_kinds(kinds: list[str]) -> dict[str, Any]:
    """Like `_complete_standard_input`, but lets each content slide choose its
    own single top-level component kind. Used to reproduce the real-world bug
    where consecutive `wide` slides use *different* component kinds
    (info-cards -> process -> process) and therefore never trip the
    exact-signature-based `repeated_component_signature` check, even though
    they render as the same "wide + single centered component" visual beat.
    """
    slides: list[dict[str, Any]] = []
    traces: list[dict[str, Any]] = []
    for index, kind in enumerate(kinds):
        title = f"第 {index + 1} 个结论由来源事实支撑"
        title_ref = f"trace-title-{index + 1:02d}"
        body_ref = f"trace-body-{index + 1:02d}"
        page = index + 4
        if kind == "statement":
            component_data: dict[str, Any] = {
                "text": f"第 {index + 1} 项来源事实说明平台能力已经进入业务流程"
            }
            body_pointer_suffix = "text"
        elif kind == "info-cards":
            component_data = {
                "items": [
                    {"title": "标杆企业", "text": "多家企业陆续启动平台迁移"},
                    {"title": "迁移趋势", "text": "自去年以来持续完成切换"},
                ]
            }
            body_pointer_suffix = "items"
        elif kind == "process":
            component_data = {
                "steps": [
                    {"title": "第一步", "text": "组织在线与管理在线"},
                    {"title": "第二步", "text": "业务在线"},
                ]
            }
            body_pointer_suffix = "steps"
        else:
            raise ValueError(f"unsupported fixture component kind: {kind}")

        slides.append(
            {
                "title": title,
                "layout": "wide",
                "intent": {
                    "evidence_refs": [title_ref, body_ref],
                    "implication": "该事实帮助管理者形成明确的平台选择判断",
                },
                "source_refs": [title_ref, body_ref],
                "components": [
                    {
                        "kind": kind,
                        "data": component_data,
                        "source_refs": [body_ref],
                    }
                ],
            }
        )
        traces.extend(
            (
                _trace(
                    trace_id=title_ref,
                    field_path=f"sections[0].slides[{index}].title",
                    field_pointer=f"/sections/0/slides/{index}/title",
                    excerpt=title,
                    page=page,
                ),
                _trace(
                    trace_id=body_ref,
                    field_path=(
                        f"sections[0].slides[{index}].components[0]"
                        f".data.{body_pointer_suffix}"
                    ),
                    field_pointer=(
                        f"/sections/0/slides/{index}/components/0/data/"
                        f"{body_pointer_suffix}"
                    ),
                    excerpt=title,
                    page=page,
                ),
            )
        )
    return {
        "metadata": {
            "deck_id": "quality-closure-mixed-kinds",
            "title": "企业办公平台重塑",
            "subtitle": "AI 提效浪潮下的选型判断",
            "department": "金蝶云之家",
            "speaker": "示例汇报人",
        },
        "presentation_contract": {
            "audience": "企业管理者与数字化负责人",
            "objective": "解释企业办公平台在 AI 时代的选型变化",
            "decision_or_action": "形成平台评估框架",
            "duration_minutes": 20,
            "target_slides": len(kinds) + 3,
            "long_deck_reason": "",
        },
        "source_registry": [
            {
                "id": "old-html",
                "kind": "rendered-source",
                "file_name": "旧版演示.html",
                "sha256": "a" * 64,
                "assurance": "rendered-source",
            }
        ],
        "sections": [{"title": "判断依据", "slides": slides}],
        "closing": {},
        "legal": False,
        "source_trace": traces,
    }


def test_long_deck_lint_detects_repeated_wide_skeleton_across_different_kinds(
    tmp_path: Path,
) -> None:
    """Regression test for a real deck (P4-P6) where info-cards -> process ->
    process, all on `wide` layout, was not flagged: the exact-signature check
    resets its run counter on the info-cards -> process kind change, so the
    two `process` slides alone never reach the fatal run length of 3. This
    padded the front of the deck up to 8 content slides (the lint's minimum)
    with plain statement slides so only the repro window is under test.
    """
    kinds = ["info-cards", "process", "process"] + ["statement"] * 5
    raw = _standard_input_with_component_kinds(kinds)
    source = tmp_path / "input.yaml"
    _write_yaml(source, raw)

    relaxed = generate_file(
        "standard",
        source,
        tmp_path / "relaxed.html",
        strict=False,
        browser_runner=_passing_browser_runner,
    )
    strict = generate_file(
        "standard",
        source,
        tmp_path / "strict.html",
        strict=True,
        browser_runner=_passing_browser_runner,
    )

    assert relaxed.ok, relaxed.report.to_dict()
    assert "repeated_component_signature" in set(relaxed.report.codes)
    assert not strict.ok
    assert "repeated_component_signature" in {
        issue.code for issue in strict.report.fatal
    }


def test_long_deck_lint_does_not_flag_a_genuinely_varied_wide_run(
    tmp_path: Path,
) -> None:
    """Sanity check: alternating `wide` with a non-`wide` layout so no 3-in-a
    -row `wide` skeleton exists anywhere in the deck must not be flagged."""
    kinds = [
        "info-cards",
        "process",
        "statement",
        "info-cards",
        "process",
        "statement",
        "info-cards",
        "process",
    ]
    raw = _standard_input_with_component_kinds(kinds)
    # Alternate every other slide onto `two-column` (with two info-cards
    # components, since two-column cannot host full-span components such as
    # `process`) so no run of `wide` slides ever reaches length 3.
    for slide_index in (1, 4, 7):
        slide = raw["sections"][0]["slides"][slide_index]
        slide["layout"] = "two-column"
        slide["components"][0]["kind"] = "info-cards"
        slide["components"][0]["data"] = {
            "items": [
                {"title": "标杆企业", "text": "多家企业陆续启动平台迁移"},
                {"title": "迁移趋势", "text": "自去年以来持续完成切换"},
            ]
        }
        original_body_ref = f"trace-body-{slide_index + 1:02d}"
        for trace in raw["source_trace"]:
            if trace["id"] == original_body_ref:
                trace["field_path"] = (
                    f"sections[0].slides[{slide_index}].components[0].data.items"
                )
                trace["field_pointer"] = (
                    f"/sections/0/slides/{slide_index}/components/0/data/items"
                )
        extra_ref = f"trace-body-{slide_index + 1:02d}-extra"
        slide["components"].append(
            {
                "kind": "metrics",
                "data": {
                    "items": [
                        {"value": "1项", "label": "来自同一登记来源的补充说明"},
                    ]
                },
                "source_refs": [extra_ref],
            }
        )
        raw["source_trace"].append(
            _trace(
                trace_id=extra_ref,
                field_path=(
                    f"sections[0].slides[{slide_index}].components[1].data.items"
                ),
                field_pointer=(
                    f"/sections/0/slides/{slide_index}/components/1/data/items"
                ),
                excerpt="来自同一登记来源的补充说明",
                page=10 + slide_index,
            )
        )
    source = tmp_path / "input.yaml"
    _write_yaml(source, raw)

    strict = generate_file(
        "standard",
        source,
        tmp_path / "strict.html",
        strict=True,
        browser_runner=_passing_browser_runner,
    )

    assert strict.ok, strict.report.to_dict()
    assert "repeated_component_signature" not in set(strict.report.codes)


def test_layout_contract_warns_when_relaxed_and_blocks_when_strict(tmp_path: Path) -> None:
    raw = _complete_standard_input()
    raw["sections"][0]["slides"][0]["layout"] = "two-column"
    source = tmp_path / "input.yaml"
    _write_yaml(source, raw)

    relaxed_output = tmp_path / "relaxed.html"
    relaxed = generate_file(
        "standard",
        source,
        relaxed_output,
        strict=False,
        browser_runner=_passing_browser_runner,
    )
    strict_output = tmp_path / "strict.html"
    strict = generate_file(
        "standard",
        source,
        strict_output,
        strict=True,
        browser_runner=_passing_browser_runner,
    )

    assert relaxed.ok, relaxed.report.to_dict()
    assert relaxed_output.is_file()
    assert {
        issue.severity
        for issue in _issues_with_code(relaxed, "standard_layout_component_contract")
    } == {"warning"}
    assert not strict.ok
    assert not strict_output.exists()
    assert {
        issue.severity
        for issue in _issues_with_code(strict, "standard_layout_component_contract")
    } == {"fatal"}


def test_missing_presentation_contract_and_slide_intent_are_mode_aware(
    tmp_path: Path,
) -> None:
    raw = _complete_standard_input()
    raw.pop("presentation_contract")
    raw["sections"][0]["slides"][0].pop("intent")
    source = tmp_path / "input.yaml"
    _write_yaml(source, raw)

    relaxed = generate_file(
        "standard",
        source,
        tmp_path / "relaxed.html",
        strict=False,
        browser_runner=_passing_browser_runner,
    )
    strict = generate_file(
        "standard",
        source,
        tmp_path / "strict.html",
        strict=True,
        browser_runner=_passing_browser_runner,
    )

    assert relaxed.ok, relaxed.report.to_dict()
    assert "standard_presentation_contract_missing" in relaxed.report.codes
    assert "standard_slide_intent_missing" in relaxed.report.codes
    assert all(
        issue.severity == "warning"
        for issue in relaxed.report.issues
        if issue.code
        in {
            "standard_presentation_contract_missing",
            "standard_slide_intent_missing",
        }
    )
    assert not strict.ok
    assert {
        "standard_presentation_contract_missing",
        "standard_slide_intent_missing",
    }.issubset(set(strict.report.codes))
    assert all(
        issue.severity == "fatal"
        for issue in strict.report.issues
        if issue.code
        in {
            "standard_presentation_contract_missing",
            "standard_slide_intent_missing",
        }
    )


def test_long_deck_lint_detects_component_monoculture_and_repeated_signature(
    tmp_path: Path,
) -> None:
    raw = _complete_standard_input(content_count=8)
    source = tmp_path / "input.yaml"
    _write_yaml(source, raw)

    relaxed = generate_file(
        "standard",
        source,
        tmp_path / "relaxed.html",
        strict=False,
        browser_runner=_passing_browser_runner,
    )
    strict = generate_file(
        "standard",
        source,
        tmp_path / "strict.html",
        strict=True,
        browser_runner=_passing_browser_runner,
    )

    assert relaxed.ok, relaxed.report.to_dict()
    assert {
        "component_monoculture",
        "repeated_component_signature",
    }.issubset(set(relaxed.report.codes))
    assert not strict.ok
    assert {
        "component_monoculture",
        "repeated_component_signature",
    }.issubset({issue.code for issue in strict.report.fatal})


def test_standard_source_registry_and_precise_pointer_coverage_are_required(
    tmp_path: Path,
) -> None:
    valid = _complete_standard_input()
    imprecise = copy.deepcopy(valid)
    imprecise["source_trace"][1]["field_pointer"] = "/sections/0/slides/0"
    source = tmp_path / "input.yaml"
    _write_yaml(source, imprecise)

    relaxed = generate_file(
        "standard",
        source,
        tmp_path / "relaxed.html",
        strict=False,
        browser_runner=_passing_browser_runner,
    )
    strict = generate_file(
        "standard",
        source,
        tmp_path / "strict.html",
        strict=True,
        browser_runner=_passing_browser_runner,
    )

    assert relaxed.ok, relaxed.report.to_dict()
    assert "standard_source_trace_uncovered" in relaxed.report.codes
    assert {
        issue.severity
        for issue in _issues_with_code(relaxed, "standard_source_trace_uncovered")
    } == {"warning"}
    assert not strict.ok
    assert "standard_source_trace_uncovered" in {
        issue.code for issue in strict.report.fatal
    }


def test_standard_trace_field_path_must_match_its_json_pointer(
    tmp_path: Path,
) -> None:
    raw = _complete_standard_input()
    raw["source_trace"][1]["field_path"] = (
        "sections[0].slides[0].components[0].data.unrelated"
    )
    source = tmp_path / "input.yaml"
    _write_yaml(source, raw)

    strict = generate_file(
        "standard",
        source,
        tmp_path / "strict.html",
        strict=True,
        browser_runner=_passing_browser_runner,
    )

    assert not strict.ok
    assert "standard_source_trace_invalid" in strict.report.codes


def test_standard_missing_registry_and_component_ref_have_distinct_diagnostics(
    tmp_path: Path,
) -> None:
    raw = _complete_standard_input()
    raw.pop("source_registry")
    raw["sections"][0]["slides"][0]["components"][0]["source_refs"] = []
    source = tmp_path / "input.yaml"
    _write_yaml(source, raw)

    result = generate_file(
        "standard",
        source,
        tmp_path / "strict.html",
        strict=True,
        browser_runner=_passing_browser_runner,
    )

    assert not result.ok
    assert {
        "standard_source_trace_invalid",
        "standard_source_ref_missing",
    }.issubset({issue.code for issue in result.report.fatal})


def test_complete_standard_source_mapping_has_no_source_diagnostics(
    tmp_path: Path,
) -> None:
    raw = _complete_standard_input()
    source = tmp_path / "input.yaml"
    _write_yaml(source, raw)

    result = generate_file(
        "standard",
        source,
        tmp_path / "deck.html",
        strict=False,
        browser_runner=_passing_browser_runner,
    )

    assert result.ok, result.report.to_dict()
    assert not {
        "standard_source_trace_missing",
        "standard_source_trace_invalid",
        "standard_source_trace_uncovered",
        "standard_source_ref_missing",
    }.intersection(result.report.codes)


def test_component_collection_pointer_covers_only_that_visible_collection(
    tmp_path: Path,
) -> None:
    raw = _complete_standard_input()
    slide = raw["sections"][0]["slides"][0]
    component_ref = "trace-cards"
    slide["components"] = [
        {
            "kind": "info-cards",
            "data": {
                "items": [
                    {"title": "组织上下文", "text": "理解人员、项目与协作关系"},
                    {"title": "业务上下文", "text": "读取经营数据与业务状态"},
                ]
            },
            "source_refs": [component_ref],
        }
    ]
    slide["source_refs"] = [slide["source_refs"][0], component_ref]
    slide["intent"]["evidence_refs"] = list(slide["source_refs"])
    raw["source_trace"] = [
        raw["source_trace"][0],
        _trace(
            trace_id=component_ref,
            field_path="sections[0].slides[0].components[0].data.items",
            field_pointer="/sections/0/slides/0/components/0/data/items",
            excerpt="组织上下文与业务上下文两类卡片",
            page=18,
        ),
    ]
    source = tmp_path / "input.yaml"
    _write_yaml(source, raw)

    model = STANDARD_SCENARIO.normalize(raw, strict=True)
    deck = STANDARD_SCENARIO.plan(model)
    report = STANDARD_SCENARIO.validate(model, deck)

    assert not [
        issue
        for issue in report.issues
        if issue.code == "standard_source_trace_uncovered"
        and "component" in issue.message
    ], report.to_dict()


def test_rendered_source_never_claims_primary_source_verification() -> None:
    raw = _complete_standard_input()
    model = STANDARD_SCENARIO.normalize(raw)
    deck = STANDARD_SCENARIO.plan(model)
    validated = validate_deck_or_raise(
        deck,
        scenario=STANDARD_SCENARIO,
        model=model,
    )

    html = render_deck(validated)

    assert 'data-source-trace-coverage="complete"' in html
    assert 'data-source-fact-assurance="rendered-source"' in html
    assert 'data-source-trace-status="verified"' in html
    assert 'data-source-fact-assurance="primary-source-verified"' not in html


@pytest.mark.parametrize(
    ("kind", "assurance"),
    [
        ("rendered-source", "primary-source-verified"),
        ("primary-source", "primary-source-verified"),
        ("unknown-source", "rendered-source"),
        ("unknown-source", "unverified"),
    ],
)
def test_strict_standard_rejects_unknown_or_inconsistent_source_registry_v1(
    tmp_path: Path,
    kind: str,
    assurance: str,
) -> None:
    raw = _complete_standard_input()
    raw["source_registry"][0]["kind"] = kind
    raw["source_registry"][0]["assurance"] = assurance
    source = tmp_path / "input.yaml"
    output = tmp_path / "deck.html"
    _write_yaml(source, raw)

    result = generate_file(
        "standard",
        source,
        output,
        strict=True,
        browser_runner=_passing_browser_runner,
    )

    assert not result.ok
    assert not output.exists()
    assert {
        issue.severity
        for issue in _issues_with_code(result, "standard_source_trace_invalid")
    } == {"fatal"}


@pytest.mark.parametrize(
    "file_name",
    (
        "/absolute/source.md",
        "C:/absolute/source.md",
        "sources/../source.md",
        "sources/./source.md",
        "sources//source.md",
        "sources\\..\\source.md",
    ),
)
def test_standard_policy_rejects_unsafe_source_registry_file_name(
    file_name: str,
) -> None:
    raw = _complete_standard_input()
    raw["source_registry"][0]["file_name"] = file_name
    model = STANDARD_SCENARIO.normalize(raw, strict=True)
    deck = STANDARD_SCENARIO.plan(model)

    report = STANDARD_SCENARIO.validate(model, deck)

    assert "standard_source_trace_invalid" in {
        issue.code for issue in report.fatal
    }


@pytest.mark.parametrize(
    ("kind", "assurance"),
    [
        ("rendered-source", "rendered-source"),
        ("rendered-source", "unverified"),
        ("example-source", "unverified"),
    ],
)
def test_source_registry_v1_allows_documented_kind_assurance_pairs(
    kind: str,
    assurance: str,
) -> None:
    raw = _complete_standard_input()
    raw["source_registry"][0]["kind"] = kind
    raw["source_registry"][0]["assurance"] = assurance
    model = STANDARD_SCENARIO.normalize(raw, strict=True)
    deck = STANDARD_SCENARIO.plan(model)

    report = STANDARD_SCENARIO.validate(model, deck)

    assert "standard_source_trace_invalid" not in report.codes


def test_meeting_report_trace_compatibility_keeps_existing_public_api() -> None:
    raw = {
        "meeting": {"title": "经营大会", "group": "第3组"},
        "topics": [
            {
                "title": "议题一",
                "question": "如何推进重点工作？",
                "recommendations": ["先形成试点"],
            }
        ],
    }

    relaxed = normalize_meeting(raw)
    strict = normalize_meeting(raw, strict_trace=True)

    assert relaxed.normalization_report.ok
    assert "meeting_source_trace_missing" in relaxed.normalization_report.codes
    assert not strict.normalization_report.ok
    assert "meeting_source_trace_missing" in strict.normalization_report.codes
