import json
from copy import deepcopy
from dataclasses import replace
from pathlib import Path

import pytest
import yaml

from kingdee_slide.pipeline import generate_file
from kingdee_slide.renderer.html import render_deck
from kingdee_slide.scenarios.standard import STANDARD_SCENARIO, build_deck
from kingdee_slide.scenarios.standard.normalize import normalize_standard
from kingdee_slide.validation.ir import validate_deck_or_raise
from kingdee_slide.validation.issues import ValidationReport


ROOT = Path(__file__).resolve().parents[1]


def standard_input(section_count=2):
    sections = [
        {
            "title": "上半年结果",
            "slides": [
                {
                    "title": "订阅收款达标，AI 套件保持增长",
                    "components": [
                        {
                            "kind": "metrics",
                            "data": {
                                "items": [
                                    {"label": "达成率", "value": "100%"},
                                    {"label": "示例增速", "value": "35%"},
                                ]
                            },
                        }
                    ],
                }
            ],
        },
        {
            "title": "下半年重点",
            "slides": [
                {
                    "title": "聚焦客户价值与规模复制",
                    "components": [
                        {"kind": "statement", "data": {"text": "聚焦三项任务"}}
                    ],
                }
            ],
        },
    ]
    return {
        "metadata": {
            "title": "增长来自三大战役",
            "subtitle": "2026 中期述职",
            "department": "AI 原生业务与赋能部",
            "speaker": "示例汇报人",
            "date_location": "2026.07 · 深圳",
            "confidentiality": "内部资料",
        },
        "sections": sections[:section_count],
        "closing": {"title": "谢谢", "subtitle": "共创 AI 原生管理新世界"},
        "legal": False,
    }


def test_standard_scenario_builds_role_correct_deck():
    deck = build_deck(standard_input())

    assert [slide.role for slide in deck.slides] == [
        "cover",
        "agenda",
        "section",
        "content",
        "section",
        "content",
        "closing",
    ]
    assert not deck.slides[0].components
    assert deck.slides[3].components[0].kind == "metrics"
    assert STANDARD_SCENARIO.validate(None, deck).ok


def test_one_section_omits_agenda():
    deck = build_deck(standard_input(section_count=1))
    assert [slide.role for slide in deck.slides] == ["cover", "section", "content", "closing"]


def test_sparse_two_items_use_wide_readable_layout_without_empty_slots():
    raw = standard_input(section_count=1)
    raw["sections"][0]["slides"][0]["components"] = [
        {
            "kind": "bullet-list",
            "data": {"items": [{"text": "观点一"}, {"text": "观点二"}]},
        }
    ]
    deck = build_deck(raw)
    content = next(slide for slide in deck.slides if slide.role == "content")

    assert content.layout == "wide"
    assert len(content.components[0].data["items"]) == 2


def test_single_info_cards_component_normalizes_multicolumn_layout_to_wide():
    for requested_layout in ("two-column", "grid"):
        raw = standard_input(section_count=1)
        raw["sections"][0]["slides"][0] = {
            "title": "灵基覆盖企业核心业务场景",
            "layout": requested_layout,
            "components": [
                {
                    "kind": "info-cards",
                    "data": {
                        "items": [
                            {"title": "财务分析", "text": "支持即时问数与深度归因"},
                            {"title": "费用报销", "text": "专注日常费用与差旅报销"},
                            {"title": "合同处理", "text": "覆盖合同流程处理"},
                            {"title": "文档与开发", "text": "支持文档创建与软件开发"},
                        ]
                    },
                }
            ],
        }

        deck = build_deck(raw)
        content = next(slide for slide in deck.slides if slide.role == "content")

        assert content.layout == "wide"


def test_standard_policy_rejects_single_component_multicolumn_ir():
    deck = build_deck(standard_input(section_count=1))
    malformed = replace(
        deck,
        slides=tuple(
            replace(slide, layout="two-column") if slide.role == "content" else slide
            for slide in deck.slides
        ),
    )

    report = STANDARD_SCENARIO.validate(None, malformed)

    assert "standard_content_layout_empty_slot" in report.codes


def test_dense_list_splits_before_type_would_shrink():
    raw = standard_input(section_count=1)
    raw["sections"][0]["slides"][0]["components"] = [
        {
            "kind": "bullet-list",
            "data": {
                "items": [
                    {"text": f"第 {index} 项较长的来源事实，用于验证拆页而不是缩小字号"}
                    for index in range(1, 10)
                ]
            },
        }
    ]
    deck = build_deck(raw)
    contents = [slide for slide in deck.slides if slide.role == "content"]

    assert len(contents) == 2
    assert [len(slide.components[0].data["items"]) for slide in contents] == [6, 3]
    assert all(slide.layout == "wide" for slide in contents)


def test_closing_never_inherits_final_metrics():
    deck = build_deck(standard_input(section_count=1))
    assert deck.slides[-1].role == "closing"
    assert deck.slides[-1].components == ()


def test_standard_manifest_matches_scenario_implementation():
    path = ROOT / "kingdee_slide/scenarios/standard/manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))

    assert manifest["id"] == STANDARD_SCENARIO.id == "standard"
    assert manifest["module"] == "kingdee_slide.scenarios.standard"
    assert set(manifest["supported_roles"]) == {
        "cover",
        "agenda",
        "section",
        "content",
        "closing",
        "legal",
    }


def test_standard_deck_renders_through_shared_validator_and_renderer():
    deck = build_deck(standard_input())
    html = render_deck(validate_deck_or_raise(deck, scenario=STANDARD_SCENARIO))

    assert 'data-scenario="standard"' in html
    assert "增长来自三大战役" in html
    assert 'data-component-role="metrics"' in html


def test_standard_legacy_condense_maps_to_canonical_trace():
    raw = standard_input(section_count=1)
    raw["source_trace"] = [
        {
            "id": "src-legacy",
            "field_path": "sections[0].slides[0]",
            "source_excerpt": "旧版标准场景来源摘要。",
            "transform": "condense",
        }
    ]

    model = normalize_standard(raw)

    assert model.source_trace[0].transform == "summarize"
    assert model.source_trace[0].legacy_transform == "condense"


def identity_input():
    return yaml.safe_load(
        (ROOT / "tests/fixtures/standard-identity-v1.yaml").read_text(
            encoding="utf-8"
        )
    )


def passing_browser_runner(_):
    return ValidationReport()


def test_standard_identity_fixture_enters_structured_public_generate_file(tmp_path):
    source = ROOT / "tests/fixtures/standard-identity-v1.yaml"
    output = tmp_path / "standard-v1.html"

    result = generate_file(
        "standard",
        source,
        output,
        browser_runner=passing_browser_runner,
    )

    assert result.ok
    assert result.output_path == output
    assert result.deck is not None
    assert result.deck.identity_version == 1
    assert result.deck.fragment_partitions is not None


def test_standard_comparison_left_right_enters_structured_public_generate_file(
    tmp_path,
):
    raw = identity_input()
    raw["sections"][0]["slides"][0]["components"] = [
        {
            "id": "component-comparison",
            "kind": "comparison",
            "data": {
                "left": {"title": "当前", "text": "保留核心能力"},
                "right": {"title": "目标", "text": "提升规模复制"},
            },
            "source_refs": ["source-summary"],
        }
    ]
    source = tmp_path / "comparison-v1.yaml"
    source.write_text(
        yaml.safe_dump(raw, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )

    result = generate_file(
        "standard",
        source,
        tmp_path / "comparison-v1.html",
        browser_runner=passing_browser_runner,
    )

    assert result.ok
    assert result.deck is not None
    assert result.deck.identity_version == 1
    content = next(
        slide for slide in result.deck.slides if slide.id == "slide-metrics"
    )
    assert content.components[0].kind == "comparison"
    assert content.components[0].data["right"]["title"] == "目标"


def test_standard_public_entry_invalid_identity_never_calls_planner(
    tmp_path, monkeypatch
):
    raw = identity_input()
    invalid_values = (
        None,
        {},
        {"version": 0},
        {"version": 2},
        {"version": 1, "future": True},
    )
    calls = []
    scenario_type = type(STANDARD_SCENARIO)
    real_plan = scenario_type.plan

    def plan_spy(self, model):
        calls.append(model)
        return real_plan(self, model)

    monkeypatch.setattr(scenario_type, "plan", plan_spy)
    for index, identity in enumerate(invalid_values):
        candidate = deepcopy(raw)
        candidate["identity"] = identity
        source = tmp_path / f"invalid-{index}.yaml"
        source.write_text(
            yaml.safe_dump(candidate, allow_unicode=True, sort_keys=False),
            encoding="utf-8",
        )
        result = generate_file(
            "standard",
            source,
            tmp_path / f"invalid-{index}.html",
            browser_runner=passing_browser_runner,
        )
        assert not result.ok
        assert result.output_path is None
        assert set(result.report.codes) <= {
            "input_schema_invalid",
            "input_contract_error",
        }
    assert calls == []


@pytest.mark.parametrize(
    "mutator",
    [
        lambda raw: raw["sections"][0]["slides"][0]["components"][0].pop("id"),
        lambda raw: raw["sections"][0].update({"id": "sys.reserved"}),
        lambda raw: raw["sections"][0].update({"id": "user.part-02"}),
        lambda raw: raw["sections"][1].update(
            {"id": raw["sections"][0]["id"]}
        ),
        lambda raw: raw["source_trace"][0].pop("id"),
        lambda raw: raw["source_trace"][0].update(
            {"id": raw["sections"][0]["id"]}
        ),
        lambda raw: raw["sections"][0]["slides"][0]["components"][0].update(
            {
                "id": "component-table",
                "kind": "simple-table",
                "data": {"columns": ["列"], "rows": [["值"]]},
            }
        ),
    ],
)
def test_standard_public_entry_invalid_seed_matrix_never_calls_planner(
    tmp_path, monkeypatch, mutator
):
    raw = identity_input()
    mutator(raw)
    source = tmp_path / "partial.yaml"
    source.write_text(
        yaml.safe_dump(raw, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    calls = []
    scenario_type = type(STANDARD_SCENARIO)
    real_plan = scenario_type.plan

    def plan_spy(self, model):
        calls.append(model)
        return real_plan(self, model)

    monkeypatch.setattr(scenario_type, "plan", plan_spy)
    result = generate_file(
        "standard",
        source,
        tmp_path / "partial.html",
        browser_runner=passing_browser_runner,
    )

    assert not result.ok
    assert result.output_path is None
    assert calls == []


def test_standard_public_entry_old_id_like_fields_without_identity_remains_legacy(
    tmp_path,
):
    raw = identity_input()
    raw.pop("identity")
    source = tmp_path / "legacy-with-ids.yaml"
    source.write_text(
        yaml.safe_dump(raw, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )

    result = generate_file(
        "standard",
        source,
        tmp_path / "legacy-with-ids.html",
        browser_runner=passing_browser_runner,
    )

    assert result.ok
    assert result.deck is not None
    assert result.deck.identity_version is None
    assert result.deck.fragment_partitions is None
