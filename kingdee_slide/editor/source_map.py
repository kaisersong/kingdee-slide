"""Canonical source ownership expansion for EditorDoc v1."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any, Iterator

from kingdee_slide.errors import ContractError


_BINDABLE_FIELD_SEGMENT = re.compile(r"^[a-z][a-z0-9_-]{0,63}$")
_STABLE_ID = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")


def iter_component_leaf_bindings(
    data: Mapping[str, Any],
    *,
    component_binding: str,
    path: str,
) -> Iterator[tuple[str, str]]:
    """Yield the only component leaf bindings registered by EditorDoc v1.

    V1 deliberately does not recurse into arbitrary nested data and accepts no
    technical field names such as ``assetId`` as bindable field segments.
    """

    if not isinstance(data, Mapping):
        raise ContractError(f"component data must be an object at {path}")
    if not isinstance(component_binding, str):
        raise ContractError(f"component binding must be a string at {path}")

    for field, nested in data.items():
        if not isinstance(field, str):
            raise ContractError(f"component data field must be a string at {path}")
        field_path = f"{path}.{field}"
        if field == "emphasis":
            continue
        if not isinstance(nested, (Mapping, list)):
            if _BINDABLE_FIELD_SEGMENT.fullmatch(field):
                yield f"{component_binding}.{field}", field_path
            continue
        if field != "items" or not isinstance(nested, list):
            continue
        for item_index, item in enumerate(nested):
            if not isinstance(item, Mapping):
                continue
            item_id = item.get("id")
            if not isinstance(item_id, str) or not _STABLE_ID.fullmatch(item_id):
                continue
            for leaf_name, leaf_value in item.items():
                if leaf_name == "id" or isinstance(leaf_value, (Mapping, list)):
                    continue
                if not isinstance(leaf_name, str):
                    raise ContractError(
                        f"component data field must be a string at {field_path}[{item_index}]"
                    )
                if _BINDABLE_FIELD_SEGMENT.fullmatch(leaf_name):
                    yield (
                        f"{component_binding}.items.{item_id}.{leaf_name}",
                        f"{field_path}[{item_index}].{leaf_name}",
                    )


def _mapping_list(value: Any, *, path: str) -> list[Any]:
    if not isinstance(value, list):
        raise ContractError(f"source mapping requires an array at {path}")
    return value


def _owner_source_refs(owner: Mapping[str, Any], *, path: str) -> tuple[str, ...]:
    refs = owner.get("sourceRefs")
    if not isinstance(refs, list):
        raise ContractError(f"sourceRefs must be an array at {path}")
    if any(not isinstance(source_id, str) for source_id in refs):
        raise ContractError(f"sourceRefs must contain source ids at {path}")
    if len(set(refs)) != len(refs):
        raise ContractError(f"duplicate source ref at {path}")
    return tuple(refs)


def _owner_bindings(owner: Mapping[str, Any], *, path: str) -> tuple[str, ...]:
    binding = owner.get("binding")
    if not isinstance(binding, str):
        raise ContractError(f"missing binding at {path}")
    return (binding,)


def source_binding_map(doc: Mapping[str, Any]) -> dict[str, tuple[str, ...]]:
    """Return the stable actual ``binding -> source IDs`` map for a v1 document.

    The helper is intentionally total for source-mapping concerns: malformed
    owner references and leaf ownership always become ``ContractError`` rather
    than container exceptions. Callers provide a document that already passed
    the JSON Schema shape check.
    """

    if not isinstance(doc, Mapping):
        raise ContractError("EditorDoc source mapping requires an object")
    try:
        source_records = _mapping_list(doc.get("sources"), path="$.sources")
        slides = _mapping_list(doc.get("slides"), path="$.slides")
        source_ids: set[str] = set()
        for index, source in enumerate(source_records):
            if not isinstance(source, Mapping) or not isinstance(source.get("id"), str):
                raise ContractError(f"source record requires an id at $.sources[{index}]")
            source_id = source["id"]
            if source_id in source_ids:
                raise ContractError(f"duplicate source id: {source_id}")
            source_ids.add(source_id)

        mapping: dict[str, set[str]] = {}
        used_source_ids: set[str] = set()

        def register_owner(
            *,
            refs: tuple[str, ...],
            bindings: tuple[str, ...],
            owner_path: str,
        ) -> None:
            if not refs:
                return
            if not bindings:
                raise ContractError(
                    f"source refs require a registered leaf binding at {owner_path}"
                )
            for source_id in refs:
                if source_id not in source_ids:
                    raise ContractError(f"unknown source ref: {source_id} at {owner_path}")
            used_source_ids.update(refs)
            for binding in bindings:
                if not isinstance(binding, str):
                    raise ContractError(f"invalid leaf binding at {owner_path}")
                if binding in mapping:
                    raise ContractError(f"ambiguous source leaf binding: {binding}")
                mapping[binding] = set(refs)

        for slide_index, slide in enumerate(slides):
            slide_path = f"$.slides[{slide_index}]"
            if not isinstance(slide, Mapping):
                raise ContractError(f"slide must be an object at {slide_path}")
            title = slide.get("title")
            if not isinstance(title, Mapping):
                raise ContractError(f"slide title must be an object at {slide_path}")
            slide_bindings = list(_owner_bindings(title, path=f"{slide_path}.title"))
            subtitle = slide.get("subtitle")
            if subtitle is not None:
                if not isinstance(subtitle, Mapping):
                    raise ContractError(f"slide subtitle must be an object at {slide_path}")
                slide_bindings.extend(
                    _owner_bindings(subtitle, path=f"{slide_path}.subtitle")
                )
            register_owner(
                refs=_owner_source_refs(slide, path=slide_path),
                bindings=tuple(slide_bindings),
                owner_path=slide_path,
            )

            components = _mapping_list(
                slide.get("components"), path=f"{slide_path}.components"
            )
            for component_index, component in enumerate(components):
                component_path = f"{slide_path}.components[{component_index}]"
                if not isinstance(component, Mapping):
                    raise ContractError(f"component must be an object at {component_path}")
                component_binding = component.get("binding")
                data = component.get("data")
                if not isinstance(data, Mapping):
                    raise ContractError(f"component data must be an object at {component_path}")
                if not isinstance(component_binding, str):
                    raise ContractError(
                        f"component binding must be a string at {component_path}"
                    )
                bindings = tuple(
                    binding
                    for binding, _path in iter_component_leaf_bindings(
                        data,
                        component_binding=component_binding,
                        path=f"{component_path}.data",
                    )
                )
                register_owner(
                    refs=_owner_source_refs(component, path=component_path),
                    bindings=bindings,
                    owner_path=component_path,
                )

        unreferenced = sorted(source_ids - used_source_ids)
        if unreferenced:
            raise ContractError(f"unreferenced source record: {unreferenced[0]}")
        return {
            binding: tuple(sorted(mapping[binding]))
            for binding in sorted(mapping)
        }
    except ContractError:
        raise
    except (AttributeError, KeyError, TypeError) as exc:
        raise ContractError("invalid EditorDoc source mapping") from exc


__all__ = ["iter_component_leaf_bindings", "source_binding_map"]
