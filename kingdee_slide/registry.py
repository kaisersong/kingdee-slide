from __future__ import annotations

from typing import Any

from .errors import ScenarioNotFoundError


REQUIRED_SCENARIO_MEMBERS = ("id", "normalize", "plan", "validate")


class ScenarioRegistry:
    def __init__(self) -> None:
        self._scenarios: dict[str, Any] = {}

    @property
    def ids(self) -> tuple[str, ...]:
        return tuple(sorted(self._scenarios))

    def register(self, identifier: str, scenario: Any) -> None:
        if identifier in self._scenarios:
            raise ValueError(f"scenario already registered: {identifier}")
        for member in REQUIRED_SCENARIO_MEMBERS:
            if not hasattr(scenario, member):
                raise TypeError(f"missing scenario member: {member}")
        if scenario.id != identifier:
            raise ValueError(f"scenario id mismatch: {scenario.id} != {identifier}")
        self._scenarios[identifier] = scenario

    def get(self, identifier: str) -> Any:
        try:
            return self._scenarios[identifier]
        except KeyError as exc:
            raise ScenarioNotFoundError(f"unknown scenario: {identifier}") from exc
