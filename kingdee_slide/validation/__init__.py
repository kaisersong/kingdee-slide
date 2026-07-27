from typing import TYPE_CHECKING, Any

from .issues import Issue, ValidationReport

if TYPE_CHECKING:
    from .ir import ValidatedDeck


def __getattr__(name: str) -> Any:
    if name in {"ValidatedDeck", "validate_deck", "validate_deck_or_raise"}:
        from . import ir

        return getattr(ir, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

__all__ = [
    "Issue",
    "ValidatedDeck",
    "ValidationReport",
    "validate_deck",
    "validate_deck_or_raise",
]
