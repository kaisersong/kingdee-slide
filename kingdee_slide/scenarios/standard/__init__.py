from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from kingdee_slide.ir import KingdeeDeck
from kingdee_slide.validation.issues import ValidationReport

from .model import StandardModel
from .normalize import normalize_standard
from .plan import plan_standard
from .policy import validate_standard


@dataclass(frozen=True)
class StandardScenario:
    id: str = "standard"
    policy_version: str = "1"
    supported_roles: frozenset[str] = frozenset(
        {"cover", "agenda", "section", "content", "closing", "legal"}
    )

    def normalize(
        self,
        raw: Mapping[str, Any],
        source_context: Mapping[str, Any] | None = None,
        *,
        strict: bool = False,
    ) -> StandardModel:
        return normalize_standard(raw, source_context, strict=strict)

    def plan(self, model: StandardModel) -> KingdeeDeck:
        return plan_standard(model)

    def validate(self, model: StandardModel | None, deck: KingdeeDeck) -> ValidationReport:
        return validate_standard(model, deck)


STANDARD_SCENARIO = StandardScenario()


def build_deck(
    raw: Mapping[str, Any],
    *,
    strict: bool = False,
) -> KingdeeDeck:
    return STANDARD_SCENARIO.plan(STANDARD_SCENARIO.normalize(raw, strict=strict))


__all__ = ["STANDARD_SCENARIO", "StandardScenario", "build_deck", "normalize_standard", "plan_standard"]
