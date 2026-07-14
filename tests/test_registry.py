from types import SimpleNamespace

import pytest

from kingdee_slide.errors import ScenarioNotFoundError
from kingdee_slide.registry import ScenarioRegistry


def scenario(identifier="standard"):
    return SimpleNamespace(
        id=identifier,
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
    item = scenario()
    registry.register("standard", item)
    with pytest.raises(ValueError, match="already registered"):
        registry.register("standard", item)


def test_registry_rejects_incomplete_scenario():
    registry = ScenarioRegistry()
    with pytest.raises(TypeError, match="missing scenario member: validate"):
        registry.register(
            "standard",
            SimpleNamespace(id="standard", normalize=lambda raw: raw, plan=lambda model: model),
        )


def test_registry_rejects_mismatched_id_and_sorts_ids():
    registry = ScenarioRegistry()
    with pytest.raises(ValueError, match="scenario id mismatch"):
        registry.register("standard", scenario("meeting-report"))

    registry.register("standard", scenario("standard"))
    registry.register("meeting-report", scenario("meeting-report"))
    assert registry.ids == ("meeting-report", "standard")
