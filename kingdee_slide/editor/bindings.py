from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping
from typing import Any

from kingdee_slide.errors import ContractError

from .source_map import iter_component_leaf_bindings
from .types import Binding, EditorDoc


_BINDING = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")


def parse_binding(value: str) -> Binding:
    if not isinstance(value, str):
        raise ContractError("binding must be text")
    normalized = unicodedata.normalize(
        "NFC",
        value.replace("\r\n", "\n").replace("\r", "\n"),
    )
    if not _BINDING.fullmatch(normalized):
        raise ContractError(f"invalid binding: {value!r}")
    return {"path": normalized}


def _leaf_value(data: Mapping[str, Any], binding: str, component_binding: str) -> Any:
    suffix = binding[len(component_binding) + 1 :]
    parts = suffix.split(".")
    if parts[0] == "items" and len(parts) == 3:
        item_id, field = parts[1:]
        for item in data.get("items", []):
            if isinstance(item, Mapping) and item.get("id") == item_id:
                return item[field]
        raise ContractError(f"binding does not resolve: {binding}")
    if len(parts) == 1 and parts[0] in data:
        return data[parts[0]]
    raise ContractError(f"binding does not resolve: {binding}")


def bindings_for_doc(doc: EditorDoc) -> tuple[Binding, ...]:
    if not isinstance(doc, Mapping):
        raise ContractError("bindings_for_doc requires an EditorDoc object")
    result: list[Binding] = []
    seen: set[str] = set()

    def add(binding: Binding) -> None:
        path = parse_binding(binding["path"])["path"]
        if path in seen:
            raise ContractError(f"duplicate binding: {path}")
        seen.add(path)
        result.append({**binding, "path": path})

    try:
        for slide_index, slide in enumerate(doc["slides"]):
            add(
                {
                    "path": slide["title"]["binding"],
                    "policyRef": slide["title"]["policyRef"],
                    "value": slide["title"]["value"],
                }
            )
            subtitle = slide["subtitle"]
            if subtitle is not None:
                add(
                    {
                        "path": subtitle["binding"],
                        "policyRef": subtitle["policyRef"],
                        "value": subtitle["value"],
                    }
                )
            for component_index, component in enumerate(slide["components"]):
                data = component["data"]
                for binding, _ in iter_component_leaf_bindings(
                    data,
                    component_binding=component["binding"],
                    path=(
                        f"$.slides[{slide_index}].components"
                        f"[{component_index}].data"
                    ),
                ):
                    add(
                        {
                            "path": binding,
                            "policyRef": component["policyRef"],
                            "value": _leaf_value(
                                data,
                                binding,
                                component["binding"],
                            ),
                        }
                    )
    except ContractError:
        raise
    except (KeyError, TypeError) as exc:
        raise ContractError("invalid EditorDoc binding structure") from exc
    return tuple(result)


__all__ = ["bindings_for_doc", "parse_binding"]
