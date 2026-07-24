from __future__ import annotations

from collections.abc import Sequence

from kingdee_slide.ir import Component


STANDARD_LAYOUTS = frozenset(
    {
        "wide",
        "two-column",
        "grid",
        "stacked",
        "image-grid",
        "image-mosaic",
        "media-left",
        "media-right",
    }
)
MEDIA_KINDS = frozenset({"image", "video"})
FULL_SPAN_KINDS = frozenset(
    {
        "comparison",
        "process",
        "timeline",
        "matrix",
        "simple-table",
        "bar-chart",
        "donut-chart",
        "icon-grid",
        "icon-feature-list",
    }
)


def _is_compact(component: Component) -> bool:
    if component.kind == "metrics":
        return True
    if component.kind == "statement":
        return True
    if component.kind == "quote":
        text = "".join(str(component.data.get("text", "")).split())
        return len(text) <= 70
    return False


def layout_contract_error(
    layout: str,
    components: Sequence[Component],
) -> str | None:
    count = len(components)
    kinds = tuple(component.kind for component in components)
    if layout not in STANDARD_LAYOUTS:
        return f"unsupported layout: {layout or '<missing>'}"
    if layout == "wide":
        return None if count == 1 else "wide requires exactly one component"
    if layout == "two-column":
        if count != 2:
            return "two-column requires exactly two components"
        if any(kind in FULL_SPAN_KINDS for kind in kinds):
            return "two-column cannot contain full-span components"
        return None
    if layout == "grid":
        if count not in {2, 4}:
            return "grid requires exactly two or four components"
        if any(kind in FULL_SPAN_KINDS for kind in kinds):
            return "grid cannot contain full-span components"
        return None
    if layout == "stacked":
        if count not in {1, 2}:
            return "stacked requires one or two components"
        if count == 2 and not all(_is_compact(component) for component in components):
            return "two-component stacked requires compact components"
        return None
    if layout in {"media-left", "media-right"}:
        if count != 2:
            return f"{layout} requires exactly two components"
        if sum(kind in MEDIA_KINDS for kind in kinds) != 1:
            return f"{layout} requires exactly one image or video component"
        return None
    if layout == "image-grid":
        if count not in {2, 4}:
            return "image-grid requires exactly two or four components"
        if any(kind != "image" for kind in kinds):
            return "image-grid only accepts image components"
        return None
    if layout == "image-mosaic":
        if count != 3:
            return "image-mosaic requires exactly three components"
        if any(kind != "image" for kind in kinds):
            return "image-mosaic only accepts image components"
        return None
    return f"unsupported layout: {layout}"


def has_mixed_statement(components: Sequence[Component]) -> bool:
    return len(components) > 1 and any(
        component.kind == "statement" for component in components
    )


def infer_standard_layout(
    requested_layout: str,
    components: Sequence[Component],
) -> str:
    count = len(components)
    if count <= 1 and requested_layout in {"two-column", "grid"}:
        return "wide"
    if requested_layout in STANDARD_LAYOUTS:
        return requested_layout
    if count <= 1:
        return "wide"
    if count == 2:
        return "two-column"
    return "grid"


__all__ = [
    "STANDARD_LAYOUTS",
    "has_mixed_statement",
    "infer_standard_layout",
    "layout_contract_error",
]
