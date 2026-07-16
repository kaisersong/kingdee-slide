from __future__ import annotations

from kingdee_slide.pipeline import generate_file
from kingdee_slide.validation.browser import run_browser_qa

from test_pipeline import passing_browser_runner, write_standard_input


def test_browser_runtime_navigation_present_edit_and_no_js_fallback(tmp_path):
    source = tmp_path / "standard.yaml"
    output = tmp_path / "standard.html"
    write_standard_input(source)
    generated = generate_file(
        "standard", source, output, browser_runner=passing_browser_runner
    )
    assert generated.ok

    result = run_browser_qa(output, viewports=[(1280, 720)])
    runtime = result.runtime

    assert result.ok, result.report.to_dict()
    assert runtime.first_slide_visible
    assert runtime.arrow_navigation
    assert runtime.previous_navigation
    assert runtime.home_end_navigation
    assert runtime.present_api_enter_exit
    assert runtime.f5_mapping
    assert runtime.escape_exit
    assert runtime.edit_toggle
    assert runtime.javascript_disabled_visible
    assert runtime.wheel_navigation
    assert runtime.touch_navigation
    assert runtime.controls_discoverable
    assert runtime.cover_motion_contained
    assert runtime.editing_input_guard


def test_pipeline_uses_real_browser_gate_by_default_after_adapter_install(tmp_path):
    source = tmp_path / "standard.yaml"
    output = tmp_path / "standard.html"
    write_standard_input(source)

    result = generate_file("standard", source, output)

    assert result.ok, result.report.to_dict()
    assert output.exists()
    assert "browser_unavailable" not in result.report.codes


def test_browser_gate_waits_for_control_shell_transition(tmp_path):
    source = tmp_path / "standard.yaml"
    output = tmp_path / "standard.html"
    write_standard_input(source)
    generated = generate_file(
        "standard", source, output, browser_runner=passing_browser_runner
    )
    assert generated.ok
    output.write_text(
        output.read_text(encoding="utf-8").replace(
            "</head>",
            "<style>#present-exit { transition-duration: 2s !important; }</style></head>",
            1,
        ),
        encoding="utf-8",
    )

    result = run_browser_qa(output, viewports=[(1280, 720)])

    assert result.ok, result.report.to_dict()
    assert result.runtime.controls_discoverable


def test_browser_gate_rejects_legacy_four_button_rail(tmp_path):
    source = tmp_path / "standard.yaml"
    output = tmp_path / "standard.html"
    write_standard_input(source)
    generated = generate_file(
        "standard", source, output, browser_runner=passing_browser_runner
    )
    assert generated.ok
    output.write_text(
        output.read_text(encoding="utf-8").replace(
            "</body>",
            """<nav class="controls" style="position:fixed;right:14px;top:40%;opacity:1">
            <button>‹</button><button>›</button><button>✎</button><button>↓</button>
            </nav></body>""",
            1,
        ),
        encoding="utf-8",
    )

    result = run_browser_qa(output, viewports=[(1280, 720)])

    assert not result.ok
    assert "runtime_controls_discoverable" in result.report.codes
