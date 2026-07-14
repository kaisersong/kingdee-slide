from __future__ import annotations

import html
from typing import Any, Callable

from kingdee_slide.errors import RenderError
from kingdee_slide.ir import Component


def _text(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _items(component: Component) -> list[dict[str, Any]]:
    value = component.data.get("items", [])
    if not isinstance(value, list):
        raise RenderError(f"{component.kind}.items must be a list")
    return [dict(item) if isinstance(item, dict) else {"text": item} for item in value]


def _render_statement(component: Component, _: Callable[[str], str]) -> str:
    return f'<p class="statement-text editable">{_text(component.data.get("text", ""))}</p>'


def _render_bullet_list(component: Component, _: Callable[[str], str]) -> str:
    items = "".join(
        f'<li class="editable">{_text(item.get("text", item.get("title", "")))}</li>'
        for item in _items(component)
    )
    return f'<ul class="bullet-list" data-density-box>{items}</ul>'


def _render_cards(component: Component, _: Callable[[str], str]) -> str:
    cards = "".join(
        '<article class="info-card" data-density-box>'
        f'<h3 class="editable">{_text(item.get("title", ""))}</h3>'
        f'<p class="editable">{_text(item.get("text", item.get("description", "")))}</p>'
        "</article>"
        for item in _items(component)
    )
    return f'<div class="card-grid">{cards}</div>'


def _render_metrics(component: Component, _: Callable[[str], str]) -> str:
    metrics = "".join(
        '<article class="metric" data-density-box>'
        f'<strong class="metric-value editable">{_text(item.get("value", ""))}</strong>'
        f'<span class="metric-label editable">{_text(item.get("label", ""))}</span>'
        "</article>"
        for item in _items(component)
    )
    return f'<div class="metric-grid">{metrics}</div>'


def _render_comparison(component: Component, _: Callable[[str], str]) -> str:
    items = _items(component)
    if not items:
        items = [dict(component.data.get("left", {})), dict(component.data.get("right", {}))]
    columns = "".join(
        '<article class="comparison-column" data-density-box>'
        f'<h3 class="editable">{_text(item.get("title", ""))}</h3>'
        f'<p class="editable">{_text(item.get("text", item.get("description", "")))}</p>'
        "</article>"
        for item in items
        if item
    )
    return f'<div class="comparison-grid">{columns}</div>'


def _render_sequence(component: Component, _: Callable[[str], str]) -> str:
    key = "steps" if component.kind == "process" else "items"
    values = component.data.get(key, [])
    steps = "".join(
        '<article class="sequence-step" data-density-box>'
        f'<span class="sequence-index">{index:02d}</span>'
        f'<div><h3 class="editable">{_text(item.get("title", ""))}</h3>'
        f'<p class="editable">{_text(item.get("text", item.get("description", "")))}</p></div>'
        "</article>"
        for index, raw in enumerate(values, start=1)
        for item in [dict(raw) if isinstance(raw, dict) else {"title": raw}]
    )
    return f'<div class="sequence">{steps}</div>'


def _render_matrix(component: Component, _: Callable[[str], str]) -> str:
    cells = "".join(
        '<article class="matrix-cell" data-density-box>'
        f'<h3 class="editable">{_text(item.get("title", ""))}</h3>'
        f'<p class="editable">{_text(item.get("text", item.get("description", "")))}</p>'
        "</article>"
        for item in _items(component)
    )
    return f'<div class="matrix-grid">{cells}</div>'


def _render_quote(component: Component, _: Callable[[str], str]) -> str:
    return (
        '<figure class="quote" data-density-box>'
        f'<blockquote class="editable">{_text(component.data.get("text", ""))}</blockquote>'
        f'<figcaption class="editable">{_text(component.data.get("attribution", ""))}</figcaption>'
        "</figure>"
    )


def _render_image(component: Component, asset_url: Callable[[str], str]) -> str:
    src = component.data.get("src")
    if not src:
        src = asset_url(str(component.data.get("asset", "")))
    return (
        '<figure class="image-block" data-density-box>'
        f'<img src="{_text(src)}" alt="{_text(component.data.get("alt", ""))}">'
        f'<figcaption class="editable">{_text(component.data.get("caption", ""))}</figcaption>'
        "</figure>"
    )


def _render_table(component: Component, _: Callable[[str], str]) -> str:
    columns = list(component.data.get("columns", []))
    rows = list(component.data.get("rows", []))
    head = "".join(f'<th class="editable">{_text(column)}</th>' for column in columns)
    body = "".join(
        "<tr>" + "".join(f'<td class="editable">{_text(cell)}</td>' for cell in row) + "</tr>"
        for row in rows
    )
    return f'<table class="simple-table" data-density-box><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>'


RENDERERS = {
    "statement": _render_statement,
    "bullet-list": _render_bullet_list,
    "info-cards": _render_cards,
    "metrics": _render_metrics,
    "comparison": _render_comparison,
    "process": _render_sequence,
    "timeline": _render_sequence,
    "matrix": _render_matrix,
    "quote": _render_quote,
    "image": _render_image,
    "simple-table": _render_table,
}


def render_component(component: Component, asset_url: Callable[[str], str]) -> str:
    try:
        body = RENDERERS[component.kind](component, asset_url)
    except KeyError as exc:
        raise RenderError(f"unknown component renderer: {component.kind}") from exc
    density = " data-density-box" if component.kind == "statement" else ""
    return f'<div class="component {component.kind}" data-component-role="{component.kind}"{density}>{body}</div>'
