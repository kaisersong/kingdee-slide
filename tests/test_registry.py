import copy
from types import SimpleNamespace
from pathlib import Path

import pytest
import yaml

from kingdee_slide.errors import InputSchemaError, ScenarioNotFoundError
from kingdee_slide.registry import ScenarioRegistry
from kingdee_slide.scenarios.meeting_report import MEETING_REPORT_SCENARIO
from kingdee_slide.scenarios.standard import STANDARD_SCENARIO


ROOT = Path(__file__).resolve().parents[1]
STANDARD_MANIFEST = ROOT / "kingdee_slide/scenarios/standard/manifest.json"
MEETING_MANIFEST = ROOT / "kingdee_slide/scenarios/meeting_report/manifest.json"


def scenario(identifier="standard"):
    return SimpleNamespace(
        id=identifier,
        policy_version="1",
        supported_roles=frozenset({"cover", "agenda", "section", "content", "closing"}),
        normalize=lambda raw, context=None: raw,
        plan=lambda model: model,
        validate=lambda model, deck: (),
    )


def test_registry_rejects_unknown_scenario():
    registry = ScenarioRegistry()
    with pytest.raises(ScenarioNotFoundError, match="unknown scenario: missing"):
        registry.get("missing")


def test_registry_rejects_duplicate_ids():
    registry = ScenarioRegistry()
    registry.register_from_manifest(STANDARD_SCENARIO, STANDARD_MANIFEST)
    with pytest.raises(ValueError, match="already registered"):
        registry.register_from_manifest(STANDARD_SCENARIO, STANDARD_MANIFEST)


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
def test_standard_schema_rejects_unsafe_source_registry_file_name(
    file_name: str,
) -> None:
    raw = yaml.safe_load(
        (ROOT / "examples/standard-midyear-report.yaml").read_text(
            encoding="utf-8"
        )
    )
    raw = copy.deepcopy(raw)
    raw["source_registry"][0]["file_name"] = file_name
    registry = ScenarioRegistry()
    registered = registry.register_from_manifest(
        STANDARD_SCENARIO,
        STANDARD_MANIFEST,
    )

    with pytest.raises(InputSchemaError):
        registered.validate_input(raw)


def test_registry_rejects_incomplete_scenario():
    registry = ScenarioRegistry()
    with pytest.raises(TypeError, match="missing scenario member: validate"):
        registry.register_from_manifest(
            SimpleNamespace(
                id="standard",
                policy_version="1",
                supported_roles=frozenset(),
                normalize=lambda raw: raw,
                plan=lambda model: model,
            ),
            STANDARD_MANIFEST,
        )


def test_registry_rejects_mismatched_id_and_sorts_ids():
    registry = ScenarioRegistry()
    with pytest.raises(ValueError, match="scenario id mismatch"):
        registry.register(
            "meeting-report",
            STANDARD_SCENARIO,
            STANDARD_MANIFEST,
        )

    registry.register_from_manifest(STANDARD_SCENARIO, STANDARD_MANIFEST)
    registry.register_from_manifest(MEETING_REPORT_SCENARIO, MEETING_MANIFEST)
    assert registry.ids == ("meeting-report", "standard")
