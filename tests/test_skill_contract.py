from __future__ import annotations

import re
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[1]


def load_skill() -> tuple[dict[str, str], str]:
    text = (ROOT / "SKILL.md").read_text(encoding="utf-8")
    match = re.fullmatch(r"---\n(.*?)\n---\n(.*)", text, flags=re.DOTALL)
    assert match, "SKILL.md must have one YAML frontmatter block"
    metadata = yaml.safe_load(match.group(1))
    assert isinstance(metadata, dict)
    return metadata, match.group(2)


def test_skill_metadata_is_trigger_only_and_portable():
    metadata, body = load_skill()

    assert metadata.keys() == {"name", "description"}
    assert metadata["name"] == "kingdee-slide"
    description = metadata["description"]
    assert description.startswith("Use when ")
    assert "Kingdee" in description
    assert "standard" in description.lower()
    assert "meeting" in description.lower()
    assert "generate.py" not in description
    assert len(description) <= 500
    assert len(body.splitlines()) < 500
    assert "/Users/" not in body


def test_skill_routes_scenarios_and_export_without_ambiguity():
    _, body = load_skill()

    assert "route `kingdee-slide`" in body
    assert "references/standard.md" in body
    assert "references/meeting-report.md" in body
    assert "--scenario standard" in body
    assert "--scenario meeting-report" in body
    assert "python3 scripts/generate.py" in body
    assert "$kai-html-export" in body
    assert "defer-plugins" in body


def test_skill_states_non_negotiable_delivery_gates():
    _, body = load_skill()

    assert "cover_policy` 必须记为 `refuse-kpi" in body
    assert "cover_policy` 均固定为 `identity-only" in body
    assert "type_strategy` 均固定为 `split-before-shrink" in body
    required_phrases = (
        "Microsoft YaHei",
        "18px",
        "split-before-shrink",
        "identity-only",
        "single-file HTML",
        "scripts/browser_qa.py",
        "Do not hand-edit",
    )
    for phrase in required_phrases:
        assert phrase in body


def test_progressive_references_cover_brand_content_and_scenario_ownership():
    expected = {
        "brand-standard.md",
        "content-rules.md",
        "scenario-authoring.md",
        "standard.md",
        "meeting-report.md",
    }
    assert expected.issubset({path.name for path in (ROOT / "references").glob("*.md")})

    brand = (ROOT / "references/brand-standard.md").read_text(encoding="utf-8")
    content = (ROOT / "references/content-rules.md").read_text(encoding="utf-8")
    authoring = (ROOT / "references/scenario-authoring.md").read_text(encoding="utf-8")
    assert "Microsoft YaHei" in brand
    assert "KPI" in brand
    assert "18px" in brand
    assert "source_trace" in content
    assert "normalize -> plan -> validate" in authoring


def test_openai_metadata_matches_skill_without_runtime_dependencies():
    payload = yaml.safe_load((ROOT / "agents/openai.yaml").read_text(encoding="utf-8"))

    assert payload.keys() == {"interface"}
    assert payload["interface"] == {
        "display_name": "Kingdee Slide",
        "short_description": "Generate standard and meeting Kingdee HTML decks",
        "default_prompt": "Use $kingdee-slide to create a validated Kingdee HTML presentation from my material.",
    }
