from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from kingdee_slide.errors import ContractError

from .schema import _decode_editor_doc_json


def load_json_fixture(path: str | Path) -> Mapping[str, Any]:
    fixture_path = Path(path)
    try:
        raw = fixture_path.read_bytes()
    except OSError as exc:
        raise ContractError(f"cannot load JSON fixture: {fixture_path}") from exc
    return _decode_editor_doc_json(raw)


__all__ = ["load_json_fixture"]
