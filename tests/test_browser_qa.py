from __future__ import annotations

import base64
import json
from pathlib import Path

import pytest
import yaml

from kingdee_slide.pipeline import generate_file
from kingdee_slide.validation.browser import browser_available, run_browser_qa

from test_pipeline import passing_browser_runner, write_standard_input


@pytest.fixture(scope="module")
def browser_result(tmp_path_factory):
    work = tmp_path_factory.mktemp("browser-qa")
    source = work / "standard.yaml"
    output = work / "standard.html"
    write_standard_input(source)
    generated = generate_file(
        "standard", source, output, browser_runner=passing_browser_runner
    )
    assert generated.ok, generated.report.to_dict()
    result = run_browser_qa(
        output,
        viewports=[(1280, 720), (390, 844)],
        work_dir=work / "artifacts",
        report_path=work / "artifacts/browser.json",
    )
    return result


def test_chromium_is_available_without_skip():
    available, detail = browser_available()

    assert available, detail


def test_browser_qa_checks_cover_type_floor_overflow_and_titles(browser_result):
    assert browser_result.ok, browser_result.report.to_dict()
    assert len(browser_result.viewports) == 2
    for viewport in browser_result.viewports:
        cover = viewport.slides[0]
        content = next(slide for slide in viewport.slides if slide.role == "content")
        assert cover.role == "cover"
        assert cover.component_roles == ()
        assert cover.title_line_count <= 2
        assert content.title_line_count <= 2
        assert min(content.body_font_sizes) >= 18
        assert not content.overflow
        assert not content.overlap
        assert content.framed_in_viewport
        assert content.title_balanced
        assert content.occupancy >= browser_result.occupancy_threshold
        assert content.empty_grid_slots == 0


def test_browser_qa_saves_nonblank_screenshots_and_json(browser_result):
    assert browser_result.screenshots
    assert all(Path(path).is_file() for path in browser_result.screenshots)
    assert all(slide.nonblank_pixels for viewport in browser_result.viewports for slide in viewport.slides)
    report_path = Path(browser_result.report_path)
    payload = json.loads(report_path.read_text(encoding="utf-8"))

    assert payload["ok"] is True
    assert payload["origin"].startswith("file://")
    assert len(payload["viewports"]) == 2
    assert payload["runtime"]["wheel_navigation"] is True
    assert payload["runtime"]["touch_navigation"] is True
    assert payload["runtime"]["controls_discoverable"] is True
    assert payload["runtime"]["cover_motion_contained"] is True
    assert payload["runtime"]["editing_input_guard"] is True


def test_browser_qa_serializes_all_geometry_audit_states(browser_result):
    content = next(
        slide
        for slide in browser_result.viewports[0].slides
        if slide.role == "content"
    )
    measurements = content.to_dict()["state_measurements"]

    assert [measurement["state"] for measurement in measurements] == [
        "normal",
        "editing",
        "presenting",
    ]
    assert all(
        {
            "state",
            "viewport",
            "overflow",
            "overlap",
            "safe_area_violation",
            "framed_in_viewport",
            "visible",
            "text_length",
            "collisions",
        }.issubset(measurement)
        for measurement in measurements
    )
    assert all(
        collision["state"] == measurement["state"]
        for measurement in measurements
        for collision in measurement["collisions"]
    )


def test_browser_qa_rejects_editing_and_presenting_only_collisions(tmp_path):
    source = tmp_path / "state-collisions.yaml"
    output = tmp_path / "state-collisions.html"
    write_standard_input(source)
    generated = generate_file(
        "standard", source, output, browser_runner=passing_browser_runner
    )
    assert generated.ok, generated.report.to_dict()
    output.write_text(
        output.read_text(encoding="utf-8").replace(
            "</style>",
            """
body.editing .edit-actions {
  left: 300px !important;
  top: 220px !important;
  bottom: auto !important;
  width: 360px !important;
  height: 220px !important;
}
body.presenting.present-controls-visible #present-exit {
  left: 360px !important;
  top: 240px !important;
  right: auto !important;
  width: 320px !important;
  height: 180px !important;
}
</style>
""",
            1,
        ),
        encoding="utf-8",
    )

    result = run_browser_qa(output, viewports=[(1280, 720)])

    state_collisions = [
        issue
        for issue in result.report.issues
        if issue.code == "runtime_control_overlap"
        and issue.details.get("state") in {"editing", "presenting"}
    ]
    assert {issue.details["state"] for issue in state_collisions} == {
        "editing",
        "presenting",
    }
    assert all(
        issue.details["viewport"] == "1280x720"
        and len(issue.details["selectors"]) == 2
        and set(issue.details["rects"]) == {"left", "right"}
        and issue.details["overlap"]["width"] > 2
        and issue.details["overlap"]["height"] > 2
        for issue in state_collisions
    )
    selector_pairs = {
        (
            issue.details["state"],
            tuple(issue.details["selectors"]),
        )
        for issue in state_collisions
    }
    assert (
        "editing",
        (".content-area", ".edit-actions"),
    ) in selector_pairs
    assert (
        "presenting",
        (".content-area", "#present-exit"),
    ) in selector_pairs


@pytest.mark.parametrize(
    "hidden_declaration",
    (
        "display: none !important;",
        "visibility: hidden !important;",
        "opacity: 0 !important;",
    ),
)
def test_browser_qa_rejects_state_only_hidden_slides(
    tmp_path,
    hidden_declaration,
):
    source = tmp_path / "state-visibility.yaml"
    output = tmp_path / "state-visibility.html"
    write_standard_input(source)
    generated = generate_file(
        "standard", source, output, browser_runner=passing_browser_runner
    )
    assert generated.ok, generated.report.to_dict()
    output.write_text(
        output.read_text(encoding="utf-8").replace(
            "</style>",
            """
body.editing:not(.presenting) section.slide.active,
body.presenting:not(.editing) section.slide.active {
  %s
}
</style>
"""
            % hidden_declaration,
            1,
        ),
        encoding="utf-8",
    )

    result = run_browser_qa(output, viewports=[(1280, 720)])

    hidden_states = {
        issue.details.get("state")
        for issue in result.report.issues
        if issue.code == "slide_invisible"
        and issue.details.get("viewport") == "1280x720"
    }
    assert hidden_states == {"editing", "presenting"}


def test_browser_qa_rejects_state_only_transparent_slide_ancestor(
    tmp_path,
):
    source = tmp_path / "ancestor-state-visibility.yaml"
    output = tmp_path / "ancestor-state-visibility.html"
    write_standard_input(source)
    generated = generate_file(
        "standard", source, output, browser_runner=passing_browser_runner
    )
    assert generated.ok, generated.report.to_dict()
    output.write_text(
        output.read_text(encoding="utf-8").replace(
            "</style>",
            """
body.editing:not(.presenting) .deck-stage,
body.presenting:not(.editing) .deck-stage {
  opacity: 0 !important;
}
</style>
""",
            1,
        ),
        encoding="utf-8",
    )

    result = run_browser_qa(output, viewports=[(1280, 720)])

    hidden_states = {
        issue.details.get("state")
        for issue in result.report.issues
        if issue.code == "slide_invisible"
        and issue.details.get("viewport") == "1280x720"
    }
    assert hidden_states == {"editing", "presenting"}


def test_browser_runtime_rejects_transparent_slide_ancestor(
    tmp_path,
):
    source = tmp_path / "ancestor-runtime-visibility.yaml"
    output = tmp_path / "ancestor-runtime-visibility.html"
    write_standard_input(source)
    generated = generate_file(
        "standard", source, output, browser_runner=passing_browser_runner
    )
    assert generated.ok, generated.report.to_dict()
    output.write_text(
        output.read_text(encoding="utf-8").replace(
            "</style>",
            ".deck-stage { opacity: 0 !important; }</style>",
            1,
        ),
        encoding="utf-8",
    )

    result = run_browser_qa(output, viewports=[(1280, 720)])

    assert result.runtime.first_slide_visible is False
    assert any(
        issue.code == "slide_invisible"
        and issue.details.get("state") == "normal"
        for issue in result.report.issues
    )


def test_intentionally_underused_content_is_rejected(tmp_path):
    source = tmp_path / "standard.yaml"
    output = tmp_path / "underused.html"
    write_standard_input(source)
    generated = generate_file(
        "standard", source, output, browser_runner=passing_browser_runner
    )
    assert generated.ok
    output.write_text(
        output.read_text(encoding="utf-8").replace(
            "</style>",
            ".content-area .component { width: 280px; justify-self: start; }"
            ".content .brand-logo { left: 100px !important; right: auto !important; }</style>",
            1,
        ),
        encoding="utf-8",
    )

    result = run_browser_qa(output, viewports=[(1280, 720)])

    assert not result.ok
    assert "occupancy_underuse" in result.report.codes
    assert "content_element_overlap" in result.report.codes
    overlap = next(
        issue
        for issue in result.report.issues
        if issue.code == "content_element_overlap"
    )
    assert overlap.details["viewport"] == "1280x720"
    assert len(overlap.details["selectors"]) == 2
    assert set(overlap.details["rects"]) == {"left", "right"}
    assert overlap.details["overlap"]["width"] > 2
    assert overlap.details["overlap"]["height"] > 2
    slide = next(
        slide
        for slide in result.slides
        if slide.slide_id == overlap.slide_id
    )
    serialized = slide.to_dict()
    assert serialized["overlap"] is True
    assert any(
        collision["kind"] == "content_element_overlap"
        for collision in serialized["collisions"]
    )


def test_browser_qa_detects_single_cjk_character_on_last_heading_line(tmp_path):
    source = tmp_path / "standard.yaml"
    output = tmp_path / "cjk-widow.html"
    write_standard_input(source)
    generated = generate_file(
        "standard", source, output, browser_runner=passing_browser_runner
    )
    assert generated.ok
    html = output.read_text(encoding="utf-8").replace(
        '<h2 class="page-title editable" data-type-role="page-title">'
        "重点业务保持增长</h2>",
        '<h2 class="page-title editable" data-type-role="page-title">'
        "甲乙丙丁戊己</h2>",
        1,
    )
    output.write_text(
        html.replace(
            "</style>",
            ".content .page-title{width:5em!important;max-width:none!important;"
            "text-wrap:wrap!important}</style>",
            1,
        ),
        encoding="utf-8",
    )

    result = run_browser_qa(output, viewports=[(1280, 720)])

    assert not result.ok
    issue = next(
        issue for issue in result.report.issues if issue.code == "cjk_heading_widow"
    )
    assert issue.slide_id
    assert issue.details["text"] == "甲乙丙丁戊己"
    assert issue.details["last_line"] == "己"


def test_browser_qa_warns_when_source_image_is_far_larger_than_rendered_size(
    tmp_path,
):
    source = tmp_path / "standard.yaml"
    output = tmp_path / "oversized-image.html"
    write_standard_input(source)
    generated = generate_file(
        "standard", source, output, browser_runner=passing_browser_runner
    )
    assert generated.ok
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="1200">'
        '<rect width="1200" height="1200" fill="#2a71ec"/></svg>'
    )
    uri = "data:image/svg+xml;base64," + base64.b64encode(svg.encode()).decode()
    html = output.read_text(encoding="utf-8").replace(
        '<div class="content-area" data-layout="wide">',
        f'<div class="content-area" data-layout="wide">'
        f'<img class="qa-oversized" src="{uri}" alt="QA">',
        1,
    )
    output.write_text(
        html.replace(
            "</style>",
            ".qa-oversized{position:absolute;width:20px;height:20px;"
            "left:400px;top:200px}</style>",
            1,
        ),
        encoding="utf-8",
    )

    result = run_browser_qa(output, viewports=[(1280, 720)])

    issue = next(
        issue
        for issue in result.report.issues
        if issue.code == "oversized_rendered_asset"
        and issue.details["natural"]["width"] == 1200
    )
    assert issue.severity == "warning"
    assert issue.details["natural"] == {"width": 1200, "height": 1200}
    assert issue.details["rendered"] == {"width": 20, "height": 20}
    assert issue.details["pixel_ratio"] > 16


def test_browser_qa_detects_hidden_leaf_text_clipping(tmp_path):
    source = tmp_path / "standard.yaml"
    output = tmp_path / "clipped.html"
    write_standard_input(source)
    generated = generate_file(
        "standard", source, output, browser_runner=passing_browser_runner
    )
    assert generated.ok
    output.write_text(
        output.read_text(encoding="utf-8").replace(
            "</style>",
            ".statement-text{width:120px!important;height:28px!important;"
            "overflow:hidden!important}</style>",
            1,
        ),
        encoding="utf-8",
    )

    result = run_browser_qa(output, viewports=[(1280, 720)])

    assert not result.ok
    assert "text_paint_overflow" in result.report.codes


def test_browser_qa_detects_wrapped_metric_value(tmp_path):
    source = tmp_path / "metrics.yaml"
    output = tmp_path / "metrics.html"
    write_standard_input(source)
    payload = yaml.safe_load(source.read_text(encoding="utf-8"))
    payload["sections"][0]["slides"][0]["components"] = [
        {
            "kind": "metrics",
            "data": {
                "items": [
                    {"label": "总订单金额", "value": "1,515万元"},
                    {"label": "总收款金额", "value": "670万元"},
                ]
            },
        }
    ]
    source.write_text(
        yaml.safe_dump(payload, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    generated = generate_file(
        "standard", source, output, browser_runner=passing_browser_runner
    )
    assert generated.ok
    output.write_text(
        output.read_text(encoding="utf-8").replace(
            "</style>",
            ".metric-value{width:72px!important;white-space:normal!important;"
            "word-break:break-all!important}</style>",
            1,
        ),
        encoding="utf-8",
    )

    result = run_browser_qa(output, viewports=[(1280, 720)])

    assert not result.ok
    assert "metric_value_wrap" in result.report.codes


def test_browser_qa_detects_text_overlap_inside_one_component(tmp_path):
    source = tmp_path / "cards.yaml"
    output = tmp_path / "cards.html"
    write_standard_input(source)
    payload = yaml.safe_load(source.read_text(encoding="utf-8"))
    payload["sections"][0]["slides"][0]["components"] = [
        {
            "kind": "info-cards",
            "data": {
                "items": [
                    {
                        "title": "签约结果",
                        "text": "重点伙伴签约与回款同步推进",
                    }
                ]
            },
        }
    ]
    source.write_text(
        yaml.safe_dump(payload, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    generated = generate_file(
        "standard", source, output, browser_runner=passing_browser_runner
    )
    assert generated.ok
    output.write_text(
        output.read_text(encoding="utf-8").replace(
            "</style>",
            ".info-card{position:relative!important}"
            ".info-card h3,.info-card p{position:absolute!important;"
            "left:48px!important;top:160px!important;margin:0!important}</style>",
            1,
        ),
        encoding="utf-8",
    )

    result = run_browser_qa(output, viewports=[(1280, 720)])

    assert not result.ok
    assert "text_paint_overlap" in result.report.codes


def test_bar_chart_and_four_step_process_fill_content_without_overflow(tmp_path):
    source = tmp_path / "visuals.yaml"
    output = tmp_path / "visuals.html"
    write_standard_input(source)
    payload = yaml.safe_load(source.read_text(encoding="utf-8"))
    payload["sections"][0]["slides"] = [
        {
            "title": "收款伙伴分层",
            "source_refs": ["src-visuals"],
            "components": [
                {
                    "kind": "bar-chart",
                    "source_refs": ["src-visuals"],
                    "data": {
                        "unit": "家",
                        "items": [
                            {"label": "全额收款", "value": 8},
                            {"label": "部分收款", "value": 3},
                            {"label": "低于50%", "value": 19},
                        ],
                    },
                }
            ],
        },
        {
            "title": "四项重点形成闭环",
            "source_refs": ["src-visuals"],
            "components": [
                {
                    "kind": "process",
                    "source_refs": ["src-visuals"],
                    "data": {
                        "steps": [
                            {"title": "催收", "text": "跟踪低收款伙伴"},
                            {"title": "激活", "text": "加强技术赋能"},
                            {"title": "标杆", "text": "打造行业案例"},
                            {"title": "转化", "text": "推进高潜签约"},
                        ]
                    },
                }
            ],
        },
        {
            "title": "30家伙伴形成三个互斥收款分层",
            "source_refs": ["src-visuals"],
            "components": [
                {
                    "kind": "donut-chart",
                    "source_refs": ["src-visuals"],
                    "data": {
                        "total_label": "伙伴总数",
                        "unit": "家",
                        "items": [
                            {"label": "全额收款", "value": 8},
                            {"label": "部分收款", "value": 3},
                            {"label": "低于50%", "value": 19},
                        ],
                    },
                }
            ],
        },
    ]
    payload["source_trace"] = [
        {
            "id": "src-visuals",
            "field_path": "sections[0].slides",
            "source_excerpt": "收款伙伴分层与后续四项重点。",
            "transform": "summarize",
        }
    ]
    source.write_text(
        yaml.safe_dump(payload, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    generated = generate_file(
        "standard", source, output, browser_runner=passing_browser_runner
    )
    assert generated.ok, generated.report.to_dict()

    result = run_browser_qa(output, viewports=[(1280, 720)])
    visual_slides = [
        slide
        for slide in result.slides
        if {"bar-chart", "donut-chart", "process"}.intersection(
            slide.component_roles
        )
    ]

    assert result.ok, result.report.to_dict()
    assert all(not slide.overflow for slide in visual_slides)
    assert all(
        slide.occupancy >= result.occupancy_threshold for slide in visual_slides
    )


def test_browser_qa_checks_interactive_target_guard_without_global_editing(tmp_path):
    source = tmp_path / "standard.yaml"
    output = tmp_path / "unguarded.html"
    write_standard_input(source)
    generated = generate_file(
        "standard", source, output, browser_runner=passing_browser_runner
    )
    assert generated.ok
    output.write_text(
        output.read_text(encoding="utf-8").replace(
            "document.body.classList.contains('editing') || isInteractiveTarget(event.target)",
            "document.body.classList.contains('editing')",
            1,
        ),
        encoding="utf-8",
    )

    result = run_browser_qa(output, viewports=[(1280, 720)])

    assert not result.ok
    assert "runtime_editing_input_guard" in result.report.codes


def test_browser_qa_reports_missing_artifact_without_throwing(tmp_path):
    result = run_browser_qa(tmp_path / "missing.html")

    assert not result.ok
    assert result.report.codes == ("artifact_missing",)


def test_browser_qa_uses_group_type_roles_and_accepts_terminal_legal_page(tmp_path):
    source = tmp_path / "group.yaml"
    output = tmp_path / "group.html"
    write_standard_input(source)
    payload = yaml.safe_load(source.read_text(encoding="utf-8"))
    payload["legal"] = True
    source.write_text(
        yaml.safe_dump(payload, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    generated = generate_file(
        "standard", source, output, browser_runner=passing_browser_runner
    )
    assert generated.ok, generated.report.to_dict()
    output.write_text(
        output.read_text(encoding="utf-8").replace(
            "</style>", ".statement-text{font-size:18px!important}</style>", 1
        ),
        encoding="utf-8",
    )

    result = run_browser_qa(output, viewports=[(1280, 720)])
    content = next(slide for slide in result.slides if slide.role == "content")

    assert "body_type_floor" in result.report.codes
    assert "closing_role_identity" not in result.report.codes
    assert result.slides[-1].role == "legal"
    assert min(dict(content.type_role_sizes)["body"]) == 18


def test_browser_qa_keeps_v1_body_floor_at_18px(tmp_path):
    source = tmp_path / "v1.yaml"
    output = tmp_path / "v1.html"
    write_standard_input(source)
    payload = yaml.safe_load(source.read_text(encoding="utf-8"))
    payload["metadata"]["brand_profile"] = "kingdee-standard-v1"
    source.write_text(
        yaml.safe_dump(payload, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    generated = generate_file(
        "standard", source, output, browser_runner=passing_browser_runner
    )
    assert generated.ok, generated.report.to_dict()
    output.write_text(
        output.read_text(encoding="utf-8").replace(
            "</style>", ".statement-text{font-size:18px!important}</style>", 1
        ),
        encoding="utf-8",
    )

    result = run_browser_qa(output, viewports=[(1280, 720)])

    assert "body_type_floor" not in result.report.codes
    assert min(
        dict(next(slide for slide in result.slides if slide.role == "content").type_role_sizes)[
            "body"
        ]
    ) == 18


def test_browser_qa_ignores_obsolete_standard_closing_title_css(tmp_path):
    source = tmp_path / "v1-closing.yaml"
    output = tmp_path / "v1-closing.html"
    write_standard_input(source)
    payload = yaml.safe_load(source.read_text(encoding="utf-8"))
    payload["metadata"]["brand_profile"] = "kingdee-standard-v1"
    payload["legal"] = False
    source.write_text(
        yaml.safe_dump(payload, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    generated = generate_file(
        "standard", source, output, browser_runner=passing_browser_runner
    )
    assert generated.ok, generated.report.to_dict()
    assert 'class="closing-title' not in output.read_text(encoding="utf-8")
    output.write_text(
        output.read_text(encoding="utf-8").replace(
            "</style>", ".closing-title{font-size:10px!important}</style>", 1
        ),
        encoding="utf-8",
    )

    result = run_browser_qa(output, viewports=[(1280, 720)])

    assert "title_type_floor" not in result.report.codes


def test_browser_qa_rejects_nonwhite_text_on_dark_surface(tmp_path):
    source = tmp_path / "dark.yaml"
    output = tmp_path / "dark.html"
    write_standard_input(source)
    generated = generate_file(
        "standard", source, output, browser_runner=passing_browser_runner
    )
    assert generated.ok, generated.report.to_dict()

    result = run_browser_qa(output, viewports=[(1280, 720)])

    assert "dark_surface_contrast" not in result.report.codes
    assert all(not slide.dark_surface_violations for slide in result.slides)

    output.write_text(
        output.read_text(encoding="utf-8").replace(
            "</style>",
            '.section-title{color:#1771EB!important}</style>',
            1,
        ),
        encoding="utf-8",
    )
    failed = run_browser_qa(output, viewports=[(1280, 720)])

    assert "dark_surface_contrast" in failed.report.codes
