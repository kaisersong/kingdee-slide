from __future__ import annotations

import json
from pathlib import Path

from kingdee_slide.pipeline import generate_file
from kingdee_slide.scenarios.standard import STANDARD_SCENARIO
from kingdee_slide.validation.issues import Issue, ValidationReport

from test_standard_quality_closure import (
    _complete_standard_input,
    _passing_browser_runner,
    _trace,
    _write_yaml,
)


def test_complete_source_coverage_matrix_is_deterministic_and_excerpt_free() -> None:
    raw = _complete_standard_input()

    model = STANDARD_SCENARIO.normalize(raw, strict=True)
    deck = STANDARD_SCENARIO.plan(model)

    matrix = deck.metadata["source_trace_coverage_matrix"]
    assert matrix == {
        "schema_version": 1,
        "result": "complete",
        "entries": [
            {
                "kind": "slide",
                "identity": "slide-03",
                "expected_field_pointers": ["/sections/0/slides/0/title"],
                "fields": [
                    {
                        "field_pointer": "/sections/0/slides/0/title",
                        "trace_ids": ["trace-title-01"],
                        "source_ids": ["old-html"],
                        "result": "covered",
                    }
                ],
                "result": "complete",
            },
            {
                "kind": "component",
                "identity": "slide-03.components[0]",
                "expected_field_pointers": [
                    "/sections/0/slides/0/components/0/data/text"
                ],
                "fields": [
                    {
                        "field_pointer": (
                            "/sections/0/slides/0/components/0/data/text"
                        ),
                        "trace_ids": ["trace-body-01"],
                        "source_ids": ["old-html"],
                        "result": "covered",
                    }
                ],
                "result": "complete",
            },
        ],
    }
    serialized = json.dumps(matrix, ensure_ascii=False, sort_keys=True)
    assert "source_excerpt" not in serialized
    assert raw["sections"][0]["slides"][0]["title"] not in serialized
    assert (
        raw["sections"][0]["slides"][0]["components"][0]["data"]["text"]
        not in serialized
    )


def test_broad_slide_pointer_does_not_cover_a_component_field() -> None:
    raw = _complete_standard_input()
    raw["source_trace"][1]["field_path"] = "sections[0].slides[0]"
    raw["source_trace"][1]["field_pointer"] = "/sections/0/slides/0"

    model = STANDARD_SCENARIO.normalize(raw, strict=True)
    deck = STANDARD_SCENARIO.plan(model)

    matrix = deck.metadata["source_trace_coverage_matrix"]
    component = matrix["entries"][1]
    assert matrix["result"] == "partial"
    assert component == {
        "kind": "component",
        "identity": "slide-03.components[0]",
        "expected_field_pointers": [
            "/sections/0/slides/0/components/0/data/text"
        ],
        "fields": [
            {
                "field_pointer": "/sections/0/slides/0/components/0/data/text",
                "trace_ids": [],
                "source_ids": [],
                "result": "uncovered",
            }
        ],
        "result": "partial",
    }


def test_matrix_global_result_preserves_invalid_unreferenced_trace_failure() -> None:
    raw = _complete_standard_input()
    invalid_trace = _trace(
        trace_id="trace-invalid-unreferenced",
        field_path="sections[0].slides[0].title",
        field_pointer="/sections/0/slides/0/title",
        excerpt="未被页面引用的无效映射",
        page=99,
    )
    invalid_trace["verified"] = False
    raw["source_trace"].append(invalid_trace)

    model = STANDARD_SCENARIO.normalize(raw, strict=True)
    deck = STANDARD_SCENARIO.plan(model)

    matrix = deck.metadata["source_trace_coverage_matrix"]
    assert all(entry["result"] == "complete" for entry in matrix["entries"])
    assert matrix["result"] == "partial"


def test_each_component_matrix_entry_uses_only_its_exact_trace_binding() -> None:
    raw = _complete_standard_input()
    slide = raw["sections"][0]["slides"][0]
    slide["components"].append(
        {
            "kind": "statement",
            "data": {"text": "第二项独立来源事实"},
            "source_refs": ["trace-body-extra"],
        }
    )
    slide["source_refs"].append("trace-body-extra")
    slide["intent"]["evidence_refs"].append("trace-body-extra")
    raw["source_trace"].append(
        _trace(
            trace_id="trace-body-extra",
            field_path="sections[0].slides[0].components[1].data.text",
            field_pointer="/sections/0/slides/0/components/1/data/text",
            excerpt="第二项独立来源事实",
            page=5,
        )
    )

    model = STANDARD_SCENARIO.normalize(raw, strict=True)
    deck = STANDARD_SCENARIO.plan(model)

    first, second = deck.metadata["source_trace_coverage_matrix"]["entries"][1:]
    assert first["fields"][0]["trace_ids"] == ["trace-body-01"]
    assert first["fields"][0]["source_ids"] == ["old-html"]
    assert second["fields"][0]["trace_ids"] == ["trace-body-extra"]
    assert second["fields"][0]["source_ids"] == ["old-html"]


def test_relaxed_auto_split_matrix_tracks_final_pages_and_field_partitions() -> None:
    raw = _complete_standard_input()
    items = [
        {"label": f"指标{index}", "value": f"{index}万元"}
        for index in range(12)
    ]
    component = raw["sections"][0]["slides"][0]["components"][0]
    component["kind"] = "metrics"
    component["data"] = {"items": items}
    raw["source_trace"][1].update(
        {
            "field_path": "sections[0].slides[0].components[0].data.items",
            "field_pointer": "/sections/0/slides/0/components/0/data/items",
            "source_excerpt": "；".join(
                f"{item['label']}{item['value']}" for item in items
            ),
        }
    )

    model = STANDARD_SCENARIO.normalize(raw, strict=False)
    deck = STANDARD_SCENARIO.plan(model)

    content_slides = [slide for slide in deck.slides if slide.role == "content"]
    matrix = deck.metadata["source_trace_coverage_matrix"]
    slide_entries = [
        entry for entry in matrix["entries"] if entry["kind"] == "slide"
    ]
    component_entries = [
        entry for entry in matrix["entries"] if entry["kind"] == "component"
    ]

    assert len(content_slides) == 2
    assert [entry["identity"] for entry in slide_entries] == [
        slide.id for slide in content_slides
    ]
    assert [entry["identity"] for entry in component_entries] == [
        f"{slide.id}.components[0]" for slide in content_slides
    ]
    assert matrix["result"] == "complete"
    assert all(entry["result"] == "complete" for entry in matrix["entries"])
    expected_fields = {
        (
            "/sections/0/slides/0/components/0/data/"
            f"items/{index}/{field}"
        )
        for index in range(12)
        for field in ("label", "value")
    }
    actual_partitions = [
        set(entry["expected_field_pointers"])
        for entry in component_entries
    ]
    assert set().union(*actual_partitions) == expected_fields
    assert actual_partitions[0].isdisjoint(actual_partitions[1])


def test_successful_generate_report_persists_the_formal_coverage_matrix(
    tmp_path: Path,
) -> None:
    raw = _complete_standard_input()
    source = tmp_path / "input.yaml"
    output = tmp_path / "deck.html"
    report = tmp_path / "generate-report.json"
    _write_yaml(source, raw)

    result = generate_file(
        "standard",
        source,
        output,
        strict=False,
        report_path=report,
        browser_runner=_passing_browser_runner,
    )

    assert result.ok, result.report.to_dict()
    assert result.deck is not None
    payload = json.loads(report.read_text(encoding="utf-8"))
    assert payload["evidence"]["source_trace_coverage_matrix"] == (
        result.deck.metadata["source_trace_coverage_matrix"]
    )


def test_strict_geometry_retry_fails_closed_before_mapping_shape_changes(
    tmp_path: Path,
) -> None:
    raw = _complete_standard_input()
    component = raw["sections"][0]["slides"][0]["components"][0]
    component["kind"] = "metrics"
    component["data"] = {
        "items": [
            {"label": "指标一", "value": "1万元"},
            {"label": "指标二", "value": "2万元"},
        ]
    }
    raw["source_trace"][1].update(
        {
            "field_path": "sections[0].slides[0].components[0].data.items",
            "field_pointer": "/sections/0/slides/0/components/0/data/items",
            "source_excerpt": "指标一1万元；指标二2万元",
        }
    )
    source = tmp_path / "input.yaml"
    output = tmp_path / "deck.html"
    report_path = tmp_path / "generate-report.json"
    _write_yaml(source, raw)
    browser_calls = 0

    def force_split_retry(_: Path) -> ValidationReport:
        nonlocal browser_calls
        browser_calls += 1
        return ValidationReport(
            (Issue("browser_overflow", "force split", slide_id="slide-03"),)
        )

    result = generate_file(
        "standard",
        source,
        output,
        strict=True,
        report_path=report_path,
        browser_runner=force_split_retry,
    )

    assert not result.ok
    assert "strict_retry_source_mapping_changed" in result.report.codes
    assert browser_calls == 1
    assert not output.exists()
    payload = json.loads(report_path.read_text(encoding="utf-8"))
    matching = [
        issue
        for issue in payload["issues"]
        if issue["code"] == "strict_retry_source_mapping_changed"
    ]
    assert len(matching) == 1
    assert matching[0]["severity"] == "fatal"


def test_strict_geometry_retry_allows_layout_only_change(
    tmp_path: Path,
) -> None:
    raw = _complete_standard_input()
    slide = raw["sections"][0]["slides"][0]
    slide["layout"] = "two-column"
    slide["components"][0] = {
        "kind": "quote",
        "data": {"text": "第一项来源事实"},
        "source_refs": ["trace-body-01"],
    }
    slide["components"].append(
        {
            "kind": "quote",
            "data": {"text": "第二项来源事实"},
            "source_refs": ["trace-body-extra"],
        }
    )
    slide["source_refs"].append("trace-body-extra")
    slide["intent"]["evidence_refs"].append("trace-body-extra")
    raw["source_trace"][1]["source_excerpt"] = "第一项来源事实"
    raw["source_trace"].append(
        _trace(
            trace_id="trace-body-extra",
            field_path="sections[0].slides[0].components[1].data.text",
            field_pointer="/sections/0/slides/0/components/1/data/text",
            excerpt="第二项来源事实",
            page=5,
        )
    )
    source = tmp_path / "input.yaml"
    output = tmp_path / "deck.html"
    _write_yaml(source, raw)
    browser_calls = 0

    def retry_layout_once(_: Path) -> ValidationReport:
        nonlocal browser_calls
        browser_calls += 1
        if browser_calls == 1:
            return ValidationReport(
                (Issue("browser_overflow", "force layout retry", slide_id="slide-03"),)
            )
        return ValidationReport()

    result = generate_file(
        "standard",
        source,
        output,
        strict=True,
        browser_runner=retry_layout_once,
    )

    assert result.ok, result.report.to_dict()
    assert browser_calls == 2
    assert output.is_file()
    assert 'data-layout="stacked"' in output.read_text(encoding="utf-8")
    assert "layout_retry_applied" in result.report.codes


def test_strict_meeting_retry_keeps_existing_shape_change_compatibility(
    tmp_path: Path,
) -> None:
    raw = {
        "topics": [
            {
                "question": "如何推进重点工作？",
                "stance": "先形成共识。",
                "recommendations": ["统一定义"],
            }
        ],
        "source_trace": [
            {
                "id": "trace-question",
                "field_path": "topics[0].question",
                "source_excerpt": "如何推进重点工作？",
                "transform": "copy",
                "verified": True,
                "missing": False,
            },
            {
                "id": "trace-stance",
                "field_path": "topics[0].stance",
                "source_excerpt": "先形成共识。",
                "transform": "copy",
                "verified": True,
                "missing": False,
            },
            {
                "id": "trace-recommendations",
                "field_path": "topics[0].recommendations",
                "source_excerpt": "统一定义",
                "transform": "copy",
                "verified": True,
                "missing": False,
            },
        ],
    }
    source = tmp_path / "meeting.yaml"
    output = tmp_path / "meeting.html"
    _write_yaml(source, raw)
    browser_calls = 0

    def force_split_then_pass(_: Path) -> ValidationReport:
        nonlocal browser_calls
        browser_calls += 1
        if browser_calls <= 2:
            return ValidationReport(
                (
                    Issue(
                        "browser_overflow",
                        "force meeting retry",
                        slide_id="slide-topic-01",
                    ),
                )
            )
        return ValidationReport()

    result = generate_file(
        "meeting-report",
        source,
        output,
        strict=True,
        browser_runner=force_split_then_pass,
    )

    assert result.ok, result.report.to_dict()
    assert browser_calls == 3
    assert output.is_file()
    assert "strict_retry_source_mapping_changed" not in result.report.codes
