"""Shared core for validated Kingdee HTML presentation decks."""

from __future__ import annotations

from typing import TYPE_CHECKING as _TYPE_CHECKING


del annotations

if _TYPE_CHECKING:
    from .ir import Component, KingdeeDeck, Slide, SourceTrace

del _TYPE_CHECKING

__all__ = ["Component", "KingdeeDeck", "Slide", "SourceTrace"]
_LAZY_IR_EXPORTS = frozenset(__all__)


def __getattr__(name: str) -> object:
    if name not in _LAZY_IR_EXPORTS:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    from importlib import import_module as _import_module

    value = getattr(_import_module(f"{__name__}.ir"), name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(
        name
        for name in set(globals()) | _LAZY_IR_EXPORTS
        if not name.startswith("_") or name.startswith("__")
    )
